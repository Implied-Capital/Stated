import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from stated import Feature, LayerWriter, RecordStore, align_returns


class PythonFeatureTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "research.sqlite"
        self.first, self.second = str(uuid4()), str(uuid4())
        base = LayerWriter(self.path, name="base", version="test", author_id="loader")
        for entity, cik in ((self.first, "0000000001"), (self.second, "0000000002")):
            base.entity(entity, "Company " + cik[-1], {"cik": cik})
        for company, filed, labels, text in (
                (self.first, "2024-03-15", ["ABC", "ABC.B"], "We raised prices by €5."),
                (self.first, "2024-06-01", ["DEF"], "Prices were unchanged."),
                (self.second, "2024-06-16", ["ABC"], "Prices rose by 1%."),
                (self.second, "2025-03-01", ["DEF"], "Another firm used the same symbol.")):
            base.source(str(uuid4()), "Quarterly report", text, about=[company],
                        attributes={"form": "10-Q", "tickers": labels, "published": filed + "T14:00:00Z"})
        base.seal()
        with RecordStore(self.path) as store:
            store.start_own_layer("fund")
        self.feature = Feature("raised", "Did prices rise?", bool, db=self.path)
        self.reader = self.enterContext(patch("stated.harness.ClaudeCode.answer_filing"))
        self.yes = json.dumps({"value": True, "passages": [1], "text": "Higher prices."})
        self.reader.return_value = self.yes

    def test_estimated_growth_across_saved_and_imported_readings(self):
        import pandas as pd

        share = Feature("share", "Share?", float, units="fraction", db=self.path)
        self.reader.side_effect = [json.dumps(dict(value=value, period=period, text="Share", passages=[1]))
                                   for value, period in ((.5, "FY2022"), (.75, "fiscal year 2023"))]
        share.run(ciks=[1], start="2024-01-01", end="2024-06-30", progress=False)
        path = self.path.parent / "sales.csv"
        path.write_text("cik,period,available,sales\n1,FY2022,2024-02-01T00:00Z,100\n"
                        "1,FY2023,2024-05-01T00:00Z,150\n")
        sales = Feature.from_table("sales", path)
        frame = (sales * (1 - share)).yoy().compute("growth")
        self.assertEqual(frame.growth.dropna().tolist(), [-.25])
        current, new_share, prior, old_share = frame.inputs.iloc[-1]
        self.assertEqual((current["row"], prior["row"]), (2, 1))
        self.assertEqual(new_share["evidence"][0]["quote"], "Prices were unchanged.")
        self.assertEqual(old_share["evidence"][0]["quote"], "We raised prices by €5.")
        other = Feature.saved("share", db=self.path)
        pd.testing.assert_frame_equal((sales * (1 - other)).yoy().compute("growth"), frame)
        self.assertEqual(self.reader.call_count, 2)
        returns = pd.DataFrame({"cik": 1, "date": ["2024-07-01", "2024-07-02"], "return": 0.01})
        self.assertEqual(align_returns(frame, returns).exposure.tolist(), [-.25])

    def test_preview_checks_evidence_and_never_persists_a_draft(self):
        self.reader.side_effect = [self.yes.replace("[1]", "[2]"), self.yes]
        sample = self.feature.preview(["abc", "ABC.B"], as_of="2024-03-31")
        self.assertEqual(sample.attrs["usage"]["calls"], 2)
        self.assertEqual(sample.raised.tolist(), [True])
        self.assertEqual(sample.cik.tolist(), ["0000000001"])
        citation, = sample.evidence.iloc[0]
        self.assertEqual(citation["quote"], "We raised prices by €5.")
        self.assertEqual(citation["end_byte"], len(citation["quote"].encode()))
        with RecordStore(self.path) as store:
            self.assertEqual(store.list_features(), ())

    def test_resolve_symbols_at_the_cutoff_before_spending(self):
        for tickers, day in ((["ABC", "DEF"], "2024-03-31"), (["DEF"], "2025-03-31")):
            with self.assertRaisesRegex(ValueError, "DEF matched"):
                self.feature.preview(tickers, as_of=day)
        self.reader.assert_not_called()
        self.assertEqual(self.feature.preview("ABC", as_of="2024-06-30").cik.tolist(), ["0000000002"])

    def test_unknown_without_a_document_keeps_its_type(self):
        sample = self.feature.preview(ciks=[2], as_of="2024-03-31")
        self.assertTrue(sample.raised.isna().all())
        self.assertEqual(str(sample.raised.dtype), "boolean")
        self.assertEqual(sample.evidence.tolist(), [[]])
        self.reader.assert_not_called()

    def test_bad_citation_fails_after_one_retry(self):
        self.reader.return_value = self.yes.replace("[1]", "[9]")
        with self.assertRaisesRegex(ValueError, "outside the excerpt"):
            self.feature.preview(ciks="1", as_of="2024-03-31")
        self.assertEqual(self.reader.call_count, 2)

    def test_input_checks_and_first_use(self):
        for key, kind in (("date", bool), ("invalid name", int), ("status", str), ("price", list)):
            with self.assertRaises(ValueError):
                Feature(key, "Question?", kind)
        with patch("stated.pull.start_from_catalog", side_effect=RuntimeError("offline")) as start, \
                patch.dict("os.environ", STATED_DB=str(self.path.parent / "new.sqlite")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                Feature("size", "What size?", str, categories=["big", "small"]).preview(["ABC"])
            start.assert_called_once()
        self.reader.assert_not_called()

    def test_estimate_run_progress_and_resume(self):
        import io
        from contextlib import redirect_stderr
        from pandas import DataFrame

        def answer(prompt, **kwargs):
            kwargs["usage"].update(total_cost_usd=0.004)
            return self.yes if "€5" in prompt else self.yes.replace("true", "false")

        self.reader.side_effect = answer
        preview = self.feature.preview("ABC", as_of="2024-03-31")
        options = dict(ciks=[1], start="2024-01-01", end="2024-09-30")
        plan = self.feature.estimate(**options, sample=preview)
        self.assertEqual(plan, dict(companies=1, scheduled=3, pending=3, estimated_readings=2,
                                    estimated_reader_usd=0.008))
        with RecordStore(self.path) as store:
            self.assertEqual(store.list_features(), ())
        self.reader.assert_called_once()
        with redirect_stderr(io.StringIO()) as progress:
            frame = self.feature.run(**options)
        self.assertIn("3/3", progress.getvalue())
        self.assertIsInstance(frame, DataFrame)
        self.assertEqual(frame.attrs["usage"]["calls"], 2)
        self.assertEqual(frame.raised.tolist(), [True, False, False])
        self.assertEqual(frame.date.dt.month.tolist(), [3, 6, 9])
        self.assertEqual(frame.raised_checked.tolist(), frame.date.tolist())
        self.assertEqual(frame.raised_as_of.dt.month.tolist(), [3, 6, 6])
        self.assertEqual(str(frame.raised_available.iloc[2]), "2024-06-01 14:00:00+00:00")
        self.assertEqual(self.feature.estimate(**options)["pending"], 0)
        with patch.dict("os.environ", STATED_RERANKER="0"):
            again = self.feature.run(**options)
        self.assertTrue(frame.equals(again))
        self.assertEqual(again.attrs["usage"]["calls"], 0)

    def test_estimate_reuses_a_check_before_the_window(self):
        from pandas import DataFrame

        # June checks the same March value against a new filing. September can reuse that check.
        self.feature.run(ciks=[1], start="2024-03-31", end="2024-06-30", progress=False)
        self.assertEqual(self.reader.call_count, 2)
        self.reader.reset_mock()
        options = dict(ciks=[1], start="2024-09-30", end="2024-09-30")
        sample = DataFrame({"raised": [True]})
        sample.attrs["usage"] = dict(calls=1, total_cost_usd=.05)
        estimate = self.feature.estimate(**options, sample=sample)
        self.assertEqual(estimate, dict(companies=1, scheduled=1, pending=1, estimated_readings=0,
                                        estimated_reader_usd=0))
        frame = self.feature.run(**options, progress=False)
        self.assertEqual(frame.attrs["usage"]["calls"], 0)
        self.assertEqual(frame.raised_as_of.iloc[0].month, 3)
        self.assertEqual(frame.raised_checked.iloc[0].month, 9)
        self.reader.assert_not_called()

    def test_estimate_respects_saved_expiry_and_backfills_before_future_readings(self):
        self.reader.return_value = json.dumps(dict(json.loads(self.yes), expires="2024-12-31"))
        self.feature.run(ciks=[1], start="2024-06-30", end="2024-06-30", progress=False)
        self.reader.return_value = self.yes
        options = dict(ciks=[1], start="2024-03-31", end="2024-12-31")
        # March needs its own filing, September reuses June, December reaches the expiry.
        estimate = self.feature.estimate(**options)
        self.assertEqual((estimate["pending"], estimate["estimated_readings"]), (3, 2))
        frame = self.feature.run(**options, progress=False)
        self.assertEqual(frame.attrs["usage"]["calls"], 2)

    def test_join_a_completed_boolean_run_to_local_returns(self):
        from pandas import DataFrame

        frame = self.feature.run(ciks=[1], start="2024-03-31", end="2024-03-31", progress=False)
        returns = DataFrame({"date": ["2024-04-01", "2024-04-02"], "cik": [1, 1], "return": [None, .01]})
        panel = align_returns(frame, returns)
        self.assertEqual(panel.exposure.tolist(), [1.])
        self.assertEqual(panel.cik.tolist(), ["0000000001"])
        self.assertEqual(panel.evidence_at.iloc[0], frame.raised_available.iloc[0])
        self.reader.assert_called_once()

    def test_universe_controls_both_readings_and_output(self):
        from pandas import DataFrame, Timestamp
        membership = DataFrame({"date": [Timestamp("2024-03-31"), Timestamp("2024-06-30")], "cik": [1, 2]})
        frame = self.feature.run(universe=membership, start="2024-01-01", end="2024-06-30", progress=False)
        self.assertEqual(frame.cik.tolist(), ["0000000001", "0000000002"])
        self.assertEqual(frame.date.tolist(), membership.date.tolist())
        self.assertEqual(frame.attrs["usage"]["calls"], 2)
        with RecordStore(self.path) as store:
            self.assertEqual(store.pending_work("raised", [self.first, self.second], end="2024-06-30").total, 2)
        all_companies = self.feature.estimate(universe="catalog", start="2024-01-01", end="2024-06-30")
        self.assertEqual(all_companies["pending"], 2)
        self.assertEqual(all_companies["estimated_readings"], 1)

    def test_failure_never_returns_a_partial_table_and_resume_only_retries_missing(self):
        options = dict(ciks=[1], start="2024-01-01", end="2024-06-30", progress=False)
        self.reader.side_effect = [self.yes, RuntimeError("offline"), self.yes]
        with self.assertRaisesRegex(RuntimeError, "Pending dates: 1.*offline"):
            self.feature.run(**options)
        self.assertEqual(self.feature.run(**options).attrs["usage"]["calls"], 1)
        self.assertEqual(self.reader.call_count, 3)

    def test_fixed_issuer_selection_and_definition_conflicts(self):
        options = dict(tickers="ABC", start="2024-01-01", end="2024-06-30", progress=False)
        frame = self.feature.run(**options)
        self.assertEqual(frame.cik.tolist(), ["0000000002"] * 2)
        self.assertTrue(frame.raised.isna().iloc[0])
        self.reader.assert_called_once()
        for feature in (Feature("raised", "Did costs rise?", bool, db=self.path),
                        Feature("raised", self.feature.question, bool, forms=["10-K"], db=self.path)):
            with self.assertRaisesRegex(ValueError, "already defined"):
                feature.run(**options)
        with self.assertRaisesRegex(ValueError, "different schedule"):
            self.feature.run(**options, frequency="monthly")
        self.reader.assert_called_once()

    def test_reject_unknown_membership_and_bad_dates_before_writing(self):
        for options in (dict(universe="russell1000"), dict(universe="catalog", tickers="ABC"),
                        dict(ciks=[1], frequency="yearly"), dict(ciks=[1], end="2023-12-31"),
                        dict(ciks=[1], end="2999-01-01"), dict(ciks=[1], workers=0)):
            with self.assertRaises(ValueError):
                self.feature.run(start="2024-01-01", **options)
        self.reader.assert_not_called()
        with RecordStore(self.path) as store:
            self.assertEqual(store.list_features(), ())

    def test_month_end_across_february_and_weekly_alignment(self):
        months = self.feature.run(ciks=[1], start="2024-01-20", end="2024-03-31",
                                  frequency="monthly", progress=False)
        self.assertEqual(months.date.dt.day.tolist(), [31, 29, 31])
        weekly = Feature("weekly", self.feature.question, bool, db=self.path)
        result = weekly.run(ciks=[1], start="2024-03-15", end="2024-03-29", frequency="weekly", progress=False)
        self.assertEqual(result.date.dt.day.tolist(), [15, 22, 29])
        with self.assertRaisesRegex(ValueError, "schedule"):
            weekly.run(ciks=[1], start="2024-03-16", end="2024-03-30", frequency="weekly")

    def test_estimate_reports_missing_usage_honestly(self):
        sample = self.feature.preview("ABC", as_of="2024-03-31")
        plan = self.feature.estimate(ciks=[1], start="2024-01-01", end="2024-03-31", sample=sample)
        self.assertEqual(plan["estimated_readings"], 1)
        self.assertIsNone(plan["estimated_reader_usd"])

    def test_review_scopes_checks_to_the_last_selection_without_opening_ask(self):
        from urllib.request import urlopen
        from pandas import DataFrame
        self.reader.side_effect = lambda prompt, **kw: (self.yes.replace("true", "false")
                                                        if "unchanged" in prompt else self.yes)
        self.feature.run(ciks=[1, 2], start="2024-01-01", end="2024-09-30", progress=False)
        membership = DataFrame({"date": ["2024-03-31", "2024-09-30"], "cik": [2, 1]})
        self.feature.run(universe=membership, start="2024-01-01", end="2024-09-30", progress=False)
        self.reader.reset_mock()
        server = self.feature.review(open_browser=False, block=False)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path):
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/{path}", timeout=5) as response:
                return json.load(response)

        panel = get(f"features/{get('status')['review']}/readings")
        self.assertTrue(panel["scoped"])
        self.assertEqual(panel["dates"], ["2024-03-31", "2024-09-30"])
        first, second = panel["rows"]
        self.assertEqual(list(first["cells"]), ["2024-09-30"])
        self.assertEqual(list(second["cells"]), ["2024-03-31"])
        self.assertIsNone(second["cells"]["2024-03-31"][0])
        value, record, day = first["cells"]["2024-09-30"]
        self.assertEqual((value, day), (False, "2024-06-30"))
        self.assertEqual(get("records/" + record)["citations"][0]["quote"], "Prices were unchanged.")
        self.reader.assert_not_called()
        self.assertFalse(self.path.with_name("research.threads.sqlite").exists())

    def test_review_reopens_only_a_matching_saved_definition(self):
        with self.assertRaisesRegex(ValueError, "Run raised"):
            self.feature.review()
        self.feature.run(ciks=[1], start="2024-01-01", end="2024-03-31", progress=False)
        with self.assertRaisesRegex(ValueError, "differs"):
            Feature("raised", "Some other question", bool, db=self.path).review()
        fresh = Feature("raised", self.feature.question, bool, db=self.path)
        with patch("stated.ui.server.run_app") as launch:
            fresh.review()
        self.assertIsNone(launch.call_args.kwargs["review"][1])
        with self.assertRaisesRegex(ValueError, "No research file"), patch("stated.pull.start_from_catalog") as start:
            Feature("x", "Read?", int, db=self.path.parent / "no.sqlite").review()
        start.assert_not_called()
