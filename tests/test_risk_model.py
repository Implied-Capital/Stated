import copy
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore

try:
    import numpy as np
    import pandas as pd
    import scipy
except ImportError:
    np = None
else:
    from stated.risk import settings
    from stated.risk.attribution import explain
    from stated.risk.business import BusinessMix
    from stated.risk.forecast import specific
    from stated.risk.model import MainModel
    from stated.risk.schedule import Schedule, trading_days, usual_source
    from stated.risk.scorecard import summarize
    from stated.risk.scoring import _variance
    from stated.risk.universe import Panel


EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples" / "risk"


@unittest.skipIf(np is None, "install the risk extra")
class RiskModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = runpy.run_path(str(EXAMPLES / "main.py"))["simulation"]()
        cls.rows = list(cls.model.forecasts())

    def test_reference_forecasts_and_post_release_settings(self):
        # Independent outputs on this fixture from the original model before integration.
        self.assertEqual(len(self.rows), 290)
        self.assertEqual(len(self.rows[0].securities), 60)
        self.assertEqual(len(self.rows[-1].securities), 62)
        self.assertEqual(self.rows[-1].settings["unexp_past"], 750)
        self.assertTrue(self.rows[-1].settings["options"]["dates"])
        self.assertIn("tail:size:high", self.rows[-1].factors)
        np.testing.assert_allclose([self.rows[42].covariance()[3, 5], self.rows[43].covariance()[3, 5],
                                    self.rows[-2].covariance()[0, 1], self.rows[-1].covariance()[0, 1]],
                                   [.000149309329, .002472462544, .000796096775, .015991670936], rtol=2e-5)
        config = settings.main(ev_after=3, ev_after_cuts=(.5, 2.), ev_after_deals=False)
        last = list(self.model.forecasts(config=config))[-1]
        np.testing.assert_allclose(last.covariance()[0, 0], .016376506, rtol=2e-5)

    def test_saved_correlations_scoring_and_issuer_attribution(self):
        f = self.rows[-2]
        data = json.loads(json.dumps(f.export(), allow_nan=False))
        self.assertTrue(data["peer_blocks"])
        x = np.array(data["exposures"])
        d = specific(np.array(data["specific_variance"]), data["peer_blocks"])
        self.assertGreater(np.abs(d - np.diag(np.diag(d))).max(), 0)
        full = x @ data["factor_covariance"] @ x.T + d
        np.testing.assert_allclose(full, f.covariance())
        weights = np.linspace(-1, 1, len(x))
        score = _variance(f, {s: i for i, s in enumerate(f.securities)}, dict(zip(f.securities, weights)))
        self.assertAlmostEqual(score, weights @ full @ weights)
        moves = dict.fromkeys(f.securities, .001)
        a = explain(f, moves)["S0"]
        b = explain(f, moves | {"S1": .15})["S0"]
        # Neither class can explain a move of the other class of the same company.
        np.testing.assert_allclose(list(a["contributions"].values()), list(b["contributions"].values()), atol=1e-12)
        self.assertAlmostEqual(sum(a["variances"].values()) + sum(a["cross_terms"].values()), full[0, 0])

    def test_walk_forward_scorecard(self):
        run = self.model.scorecard(score_from=60)
        self.assertEqual(len(run.fvar), 28)
        self.assertEqual(summarize(run)["single@1"]["scored"], 5208)
        np.testing.assert_allclose([run.fvar["single@1"][80, 0], run.fvar["full@21"][60, 0]],
                                   [.0006262809, .004260691], rtol=3e-5)
        np.testing.assert_array_equal(np.flatnonzero(np.isfinite(run.fvar["full@21"][:, 0])), [60, 81, 102, 123])

    def test_no_use_of_future_events_prices_or_option_outcomes(self):
        model = copy.deepcopy(self.model)
        model.events[33:] = ~model.events[33:]
        model.panel.ret[33:] = .50
        model.deals.attrs["close"][33:] = 1
        model.options.loc[model.options.u_row > 32, ["rv", "events_after"]] = [.1, 1]
        for i, f in enumerate(model.forecasts()):
            if i == 66:
                break
            np.testing.assert_allclose(f.covariance(), self.rows[i].covariance(), atol=1e-13)

    def test_notice_available_only_on_its_publication_date(self):
        days = trading_days()[1200:1240]
        releases = pd.DataFrame([dict(unit=0, row=r, late=False) for r in range(30, 1250, 63)])
        notices = pd.DataFrame([dict(unit=0, known=1208, row_open=1218, row_close=1219,
                                     when="before", kind="release", standing=False, table=False, accession="test")])
        full = Schedule(days, ["X"], releases=releases, notices={"all": notices})
        cut = Schedule(days, ["X"], releases=releases, notices={"all": notices}, upto=1207)
        for t in range(8):
            np.testing.assert_array_equal(full.chance(t, [0], 21), cut.chance(t, [0], 21))
        self.assertGreater(full.expected(17, [0], 1)[0], .9)
        self.assertLess(cut.expected(17, [0], 1)[0], .5)

    def test_schedule_reads_website_dates_and_prior_results_by_default(self):
        days = trading_days()[1200:1240]
        releases = pd.DataFrame([dict(unit=0, row=r, late=False) for r in range(30, 1250, 63)])

        def notice(known, named, standing=False):
            return pd.DataFrame([dict(unit=0, known=known, row_open=named, row_close=named + 1, when="before",
                                      kind="release", standing=standing, table=False, accession="test")])

        def chance(notices, t=17, **options):
            return Schedule(days, ["X"], releases=releases, notices=notices, **options).expected(t, [0], 1)[0]

        self.assertGreater(chance({"pages": notice(1208, 1218)}), .9)
        self.assertLess(chance({"pages": notice(1208, 1218)}, pages=False), .5)
        # The previous release was on row 1164. Only a standing entry published before it still counts.
        self.assertGreater(chance({"pages": notice(1150, 1218, standing=True)}), .9)
        self.assertLess(chance({"pages": notice(1150, 1218)}), .5)
        both = {"all": notice(1208, 1218), "every": notice(1208, 1221)}
        self.assertGreater(chance(both, t=20), .9)
        self.assertLess(chance(both), .5)
        self.assertGreater(chance(both, later=False), .9)
        self.assertGreater(chance({"all": notice(1208, 1218)}), .9)

    def test_absence_of_notice_adjustment_is_opt_in(self):
        days = trading_days()[1200:1240]
        ids = [f"S{i}" for i in range(70)]
        releases = pd.DataFrame([dict(unit=u, row=r, late=False) for u in range(70) for r in range(30, 1250, 63)])
        # Every past release had ten sessions' notice. None has been given for the next one.
        notices = pd.DataFrame([dict(unit=a.unit, known=a.row - 10, row_open=a.row, row_close=a.row + 1,
                                     when="before", kind="release", standing=False, table=False, accession="test")
                                for a in releases.itertuples() if 800 < a.row < 1200])
        self.assertIsNone(Schedule(days, ids, releases=releases, notices={"all": notices}).quiet)
        adjusted = Schedule(days, ids, releases=releases, notices={"all": notices}, silence=True)
        self.assertGreater(adjusted.quiet.max(), .9)

    def test_reject_undated_and_invalid_inputs(self):
        m = self.model
        with self.assertRaisesRegex(ValueError, "as-of schedule"):
            MainModel(m.panel, m.closes, convention="simulation", options=m.options)
        with self.assertRaisesRegex(ValueError, "match its trading date"):
            MainModel(m.panel, m.closes[::-1], convention="simulation")
        with self.assertRaisesRegex(ValueError, "expiry"):
            MainModel(m.panel, m.closes, convention="simulation", events=m.events,
                      schedule=m.schedule, options=m.options.assign(u_row=1)).forecasts()
        with self.assertRaisesRegex(ValueError, "increasing"):
            next(m.forecasts(config=settings.main(ev_after_cuts=(2., .5))))

    def test_one_event_per_disclosure_and_evidence_in_report(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "simulation.sqlite"
        db = self.enterContext(RecordStore(path))
        dates = ["2025-01-02", "2025-01-03"]
        lines, *_ = runpy.run_path(str(EXAMPLES / "example.py"))["prepare"](db, path, dates)
        ids = np.array([f"S{i:02d}" for i in range(32)])
        companies = np.array([f"I{i}" for i in range(32)])
        group = np.array(["industry"] * 32)
        panel = Panel(np.array(dates, dtype="datetime64[D]"), ids, ids, companies, np.zeros((2, 32)),
                      np.ones((2, 32), bool), np.ones((2, 32)), group, group, group)
        closes = [day + "T21:00:00Z" for day in dates]
        mix = BusinessMix.from_store(db, panel, closes, lines)
        self.assertEqual(len(mix.events), len(ids))
        f = next(MainModel(panel, closes, convention="test", mix=mix, styles=()).forecasts())
        record = db.read(f.diagnostics["readings"]["Power"]["S00"])
        self.assertTrue(record.attributes["citations"])
        self.assertAlmostEqual(f.diagnostics["business_mix"][0][0], record.attributes["value"])

    def test_default_business_mix_uses_cik_and_the_first_eligible_close(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "mix.sqlite"
        db = self.enterContext(RecordStore(path))
        issuer = db.create("Entity", text="Parent", attributes={"cik": "001"}, author_id="test")
        example = runpy.run_path(str(EXAMPLES / "example.py"))
        example["revenue"](db, path, [issuer], [25])
        ids = np.array(["A", "B", "C"])
        group = np.array(["industry"] * 3)
        dates = np.array(["2024-12-30", "2024-12-31", "2025-01-02"], dtype="datetime64[D]")
        panel = Panel(dates, ids, ids, np.array(["001", "001", "002"]), np.zeros((3, 3)),
                      np.ones((3, 3), bool), np.ones((3, 3)), group, group, group)
        closes = [str(d) + "T14:00:00Z" for d in dates]
        mix = BusinessMix.from_store(db, panel, closes)
        self.assertEqual([(t, j) for t, j, _ in mix.events], [(1, 0), (1, 1)])
        self.assertFalse(mix.at(0).any())  # Publication exactly at the first close.
        np.testing.assert_allclose(mix.at(2), [[.25, .75], [.25, .75], [0, 0]])
        self.assertEqual(mix.evidence[0], mix.evidence[1])
        with self.assertRaisesRegex(ValueError, "trading date"):
            BusinessMix.from_store(db, panel, closes[::-1])
        with RecordStore(path, as_of="2024-12-31", read_only=True) as cut:
            with self.assertRaisesRegex(ValueError, "cutoff"):
                BusinessMix.from_store(cut, panel, closes)

    def test_a_tie_between_notice_sources_does_not_depend_on_set_order(self):
        self.assertIsNone(usual_source([]))
        self.assertEqual(usual_source([("bw", 5), ("filed", 2), ("bw", 3)]), "bw")
        # As many from each: the one that carried the latest notice, then the first by name.
        self.assertEqual(usual_source([("bw", 5), ("filed", 9), ("bw", 3), ("filed", 2)]), "filed")
        self.assertEqual(usual_source([("filed", 9), ("bw", 9)]), "bw")
        self.assertEqual(usual_source([("prn", 4), ("gnw", 4), ("ir", 4)]), "gnw")
