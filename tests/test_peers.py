from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore, align_returns, mix_adjusted_growth
from stated.peers import _median


class MedianTests(unittest.TestCase):
    def test_weighted_median_limits_outliers_and_splits_exact_ties(self):
        self.assertEqual(_median([(99, .2), (3, .6), (7, .2)]), 3)
        self.assertEqual(_median([(7, .3), (3, .1), (3, .2)]), 5)


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class PeerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.mix = db.define_feature(key="business_mix", instructions="Revenue shares", type="number",
                                         categories=["A", "B"], min=0, max=1, author_id="test")
            self.growth = db.define_feature(key="organic_revenue_growth", instructions="Growth",
                                            type="number", author_id="test")

    def sample(self):
        self.add(1, .15, .6)
        for i, rate in enumerate([0, .01, .02, .03, 120], start=2):
            self.add(i, rate, 1)
        for i, rate in enumerate([0, .05, .10, .15, .20], start=7):
            self.add(i, rate, 0, quarter="FY" if i == 11 else "Q1",
                     filed="2024-05-10" if i == 11 else "2024-05-01")

    def add(self, cik, value, a, *, quarter="Q1", filed="2024-05-01", end="2024-03-31",
            basis="company_reported"):
        with RecordStore(self.path) as db:
            entity = db.create("Entity", text=f"Company {cik}", author_id="test", attributes={"cik": str(cik)})
            release = db.ingest_source(description="Release", document_text=f"Sales of {cik}", author_id="loader",
                                       attributes={"published": "2024-05-01T18:00:00Z", "form": "8-K"})
            db.ingest_source(description="Report", document_text=f"Report {cik}", author_id="loader",
                             attributes={"cik": str(cik), "form": "10-K" if quarter == "FY" else "10-Q",
                                         "period": end, "published": filed + "T20:00:00Z",
                                         "fiscal_year": 2024, "fiscal_period": quarter})
        with RecordStore(self.path, as_of="2024-05-01") as db:
            period = "FY2024Q4" if quarter == "FY" else "FY2024Q1"
            values = {"mix": dict(key=self.mix.key, value=1, feature=self.mix.id),
                      "growth": dict(key=self.growth.key, value=value, feature=self.growth.id,
                                     period=period, basis=basis)}
            for line, share in (("A", a), ("B", 1 - a)):
                if share:
                    values[line] = dict(key=f"business_mix:{line}", kind="business_mix", member=line,
                                        value=share, set=self.mix.id)
            db.contribute(author_id="test", records=[
                dict(ref=k, kind="Variable", text=k, attributes=v,
                     citations=[dict(source_id=release.id, quote=f"Sales of {cik}")]) for k, v in values.items()],
                links=[dict(from_id=k, to_id=entity.id, relation="about") for k in values])

    def test_line_by_line_leave_one_out_and_late_calendar_confirmation(self):
        import pandas as pd

        self.sample()
        dates = ["2024-05-09", "2024-05-10"]
        data = mix_adjusted_growth(dates, db=self.path)
        earlier = mix_adjusted_growth(dates[0], db=self.path)
        pd.testing.assert_frame_equal(earlier, data[data.date == dates[0]].reset_index(drop=True))
        self.assertEqual(earlier.status.iloc[-1], "unresolved quarter")
        self.assertEqual(earlier.status.iloc[0], "thin peer group")
        before, after = data[data.cik == "0000000001"].itertuples(index=False)
        self.assertTrue(pd.isna(before.excess_growth))
        self.assertAlmostEqual(after.peer_growth, .6 * .02 + .4 * .10)
        self.assertEqual(after.primary_growth, .02)
        self.assertAlmostEqual(after.lines[0]["mad"], .01)
        self.assertEqual(after.peer_count, 10)
        self.assertAlmostEqual(after.excess_growth, .098)
        self.assertEqual(str(after.excess_growth_available), "2024-05-10 20:00:00+00:00")
        for line in after.lines:
            self.assertEqual(len(line["peers"]), 5)
            self.assertNotIn(after.cik, [p["cik"] for p in line["peers"]])
        with RecordStore(self.path, read_only=True) as db:
            peer = after.lines[1]["peers"][-1]
            self.assertEqual(db.read(peer["member_id"]).attributes["member"], "B")
            self.assertEqual(db.read(peer["filing_id"]).attributes["form"], "10-K")
        returns = pd.DataFrame({"cik": 1, "date": ["2024-05-10", "2024-05-13", "2024-05-14"], "return": .01})
        panel = align_returns(data, returns)
        self.assertTrue(pd.isna(panel.exposure.iloc[0]))
        self.assertAlmostEqual(panel.exposure.iloc[1], .098)

    def test_filters_and_aging_never_substitute_an_ineligible_peer(self):
        self.sample()
        self.add(12, .9, 1, basis="partly_adjusted")
        self.add(13, .8, 1, end="2024-02-24")  # 36 days away
        data = mix_adjusted_growth("2024-05-10", db=self.path)
        self.assertEqual(data.status.iloc[-2], "excluded basis")
        self.assertEqual(len(data.lines.iloc[0][0]["peers"]), 5)
        self.assertTrue(mix_adjusted_growth("2024-09-01", db=self.path).excess_growth.isna().all())
        with self.assertRaisesRegex(ValueError, "bases"):
            mix_adjusted_growth("2024-05-10", db=self.path, bases=["other"])

    def test_a_missing_revision_replaces_the_previous_growth_only_from_its_cutoff(self):
        self.sample()
        initial = mix_adjusted_growth("2024-05-10", db=self.path)
        with RecordStore(self.path, as_of="2024-05-12") as db:
            db.patch(initial.growth_id.iloc[-1], author_id="test", attributes={"value": None})
        frame = mix_adjusted_growth(["2024-05-10", "2024-05-12"], db=self.path)
        target = frame[frame.cik == "0000000001"]
        self.assertEqual(target.status.tolist(), ["ok", "thin peer group"])
        self.assertTrue(target.excess_growth.isna().iloc[-1])
        self.assertEqual(frame.status.iloc[-1], "missing growth")

    def test_incidental_exposure_cannot_establish_a_benchmark(self):
        self.add(1, .15, 1)
        for i in range(2, 8):
            self.add(i, .10, .05)
        row = mix_adjusted_growth("2024-05-10", db=self.path).iloc[0]
        self.assertEqual(row.peer_count, 6)
        self.assertEqual(row.status, "thin peer group")
