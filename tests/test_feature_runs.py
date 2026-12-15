import contextlib
import io
import json
from pathlib import Path
import re
import shlex
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from stated import RecordStore
from stated import feature_runs
from stated.cli import main
from stated.features import _latest
from stated.feature_runs import run_features
from stated.harness import HarnessError, UsageLimit


class FakeHarness:
    """Stands in for an agent: at the session's cutoff it writes a value of each feature listed, confirms the
    latest, or does nothing, as the script for that (subject, date) says."""

    name = "fake"

    def __init__(self, db_path, script):
        self.db_path, self.script, self.calls = db_path, script, []

    def run(self, prompt, *, cwd, env, writable, timeout):
        subject = prompt.split("(Entity ")[1].split(")")[0]
        features = re.findall(r"^- (\w+) \(definition ([\w-]+)\)$", prompt, re.M)
        day = env["STATED_AS_OF"]
        self.calls.append((subject, day, tuple(key for key, _ in features), env["STATED_FETCH"],
                           Path(cwd).is_dir(), tuple(writable), prompt))
        action = self.script.get((subject, day), "value")
        if isinstance(action, Exception):
            raise action
        with RecordStore(self.db_path, as_of=day) as db:
            for key, feature_id in features:
                if action == "value":
                    db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "reading",
                        "attributes": {"key": key, "feature": feature_id, "value": 0.5}}],
                        links=[{"from_id": "v", "to_id": subject, "relation": "about"}])
                elif action == "confirm":
                    db.confirm_value(_latest(db, feature_id, subject).id, author_id="agent")
        return "done" if action in ("value", "confirm") else "I could not decide."


class FeatureRunTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.a = db.create("Entity", text="Bank A", author_id="setup").id
            self.b = db.create("Entity", text="Bank B", author_id="setup").id
            for key in ("runnable", "stable"):
                db.define_feature(author_id="r", key=key, type="number", min=0, max=1, instructions=f"The {key} share.")
            db.schedule_feature("runnable", every="week", start="2023-01-02")
            db.schedule_feature("stable", every="month", start="2023-01-02")
            db.define_feature(author_id="r", key="runnable_pct", type="number", formula="runnable * 100",
                              instructions="The runnable share in percent.")

    def run_with(self, script, features=("runnable",), **options):
        harness = FakeHarness(self.path, script)
        seen = []
        result = run_features(self.path, list(features), [self.a, self.b], harness=harness, reading="session", end="2023-01-16",
                              on_result=seen.append, **{"skip_unchanged": False, **options})
        return harness, result, seen

    def source(self, subject, published, **attributes):
        with RecordStore(self.path) as db:
            made = db.create("Source", text=f"Filing of {published}", author_id="setup",
                             attributes={"published": published, **attributes})
            db.create_link(made.id, subject, "about", author_id="setup")

    def test_a_run_visits_subjects_beyond_the_pending_list_limit(self):
        with RecordStore(self.path) as db:
            subjects = [db.create("Entity", text=f"Company {i}", author_id="setup").id for i in range(101)]
            db.schedule_feature("runnable", every="day", start="2020-01-01")
            page = db.pending_work("runnable", subjects, end="2022-09-26", limit=1)
            self.assertEqual((page.total, len(page.tasks)), (101000, 1))
            with self.assertRaisesRegex(ValueError, "limit"):
                db.pending_work("runnable", subjects, end="2022-09-26", limit=101000)

        # Stop at each subject's first date so the test needs no model or large export.
        def stop(path, definitions, subject_id, name, day, *args):
            return feature_runs.SessionResult(subject_id, name, day, tuple(d.key for d in definitions),
                                              False, "stopped", True)

        with mock.patch.object(feature_runs, "_session", stop), mock.patch.object(feature_runs, "derive_features",
                                                                                 return_value=()):
            run = run_features(self.path, "runnable", subjects, harness=FakeHarness(self.path, {}), reading="session", workers=3,
                               end="2022-09-26", skip_unchanged=False)
        self.assertEqual(run.remaining, page.total)
        self.assertCountEqual([s.subject_id for s in run.sessions], subjects)
        self.assertTrue(all(s.date == "2020-01-01" for s in run.sessions))

    def test_waiting_subjects_pick_up_values_already_written_by_another_run(self):
        def finish_b(result):
            if isinstance(result, feature_runs.SessionResult) and result.subject_id == self.a:
                with RecordStore(self.path, as_of=result.date) as db:
                    definition = db.read_feature("runnable")
                    db.contribute(author_id="other", records=[{"ref": "v", "kind": "Variable", "text": "reading",
                                  "attributes": {"key": "runnable", "feature": definition.id, "value": 0.5}}],
                                  links=[{"from_id": "v", "to_id": self.b, "relation": "about"}])

        harness = FakeHarness(self.path, {})
        run = run_features(self.path, ["runnable", "stable"], [self.a, self.b], harness=harness, reading="session",
                           workers=1, end="2023-01-02", on_result=finish_b)
        self.assertEqual(run.remaining, 0)
        self.assertEqual([(r.subject_id, r.keys) for r in run.sessions],
                         [(self.a, ("runnable", "stable")), (self.b, ("stable",))])

    def test_validate_the_last_subject_and_schedule_before_any_session(self):
        harness = FakeHarness(self.path, {})
        with self.assertRaises(KeyError):
            run_features(self.path, "runnable", [self.a, "unknown"], harness=harness, reading="session", end="2023-01-02")
        with self.assertRaisesRegex(ValueError, "no schedule"):
            run_features(self.path, ["runnable", "runnable_pct"], [self.a], harness=harness, reading="session", end="2023-01-02")
        self.assertEqual(harness.calls, [])

    def test_each_subject_runs_its_dates_in_order_at_their_cutoffs(self):
        harness, result, seen = self.run_with({(self.a, "2023-01-09"): "confirm"}, workers=2)
        for subject in (self.a, self.b):
            self.assertEqual([d for s, d, *_ in harness.calls if s == subject], ["2023-01-02", "2023-01-09", "2023-01-16"])
        subject, day, keys, fetch, folder, writable, prompt = harness.calls[0]
        self.assertEqual((keys, fetch, folder, writable), (("runnable",), "0", True, (self.path.parent.resolve(),)))
        self.assertIn("stated-state", prompt)
        self.assertIn('author_id "feature-run/fake"', prompt)
        self.assertEqual((result.remaining, len(result.sessions), all(s.done and s.session for s in result.sessions)),
                         (0, 6, True))
        self.assertEqual(len(seen), 6 + 2)  # Each subject's derived feature, computed once: it never changes.
        self.assertEqual({(d.subject_id, d.date, d.key, d.value) for d in result.derived},
                         {(s, "2023-01-02", "runnable_pct", 50.0) for s in (self.a, self.b)})
        self.assertEqual(self.run_with({})[1].sessions, ())  # Nothing left: running again does nothing.

    def test_features_due_on_a_date_share_one_session(self):
        harness, result, _ = self.run_with({}, features=("runnable", "stable"))
        self.assertEqual([(s, d, keys) for s, d, keys, *_ in harness.calls if s == self.a],
                         [(self.a, "2023-01-02", ("runnable", "stable")), (self.a, "2023-01-09", ("runnable",)),
                          (self.a, "2023-01-16", ("runnable",))])
        self.assertEqual((result.keys, result.remaining, len(harness.calls)), (("runnable", "stable"), 0, 6))

    def test_dates_without_a_new_document_are_confirmed_without_a_session(self):
        self.source(self.a, "2022-12-30")
        self.source(self.a, "2023-01-12")  # Read by the session on 2023-01-16, not before.
        self.source(self.b, "2023-01-03")
        harness, result, _ = self.run_with({}, skip_unchanged=True)
        self.assertEqual(sorted((s, d) for s, d, *_ in harness.calls),
                         sorted([(self.a, "2023-01-02"), (self.a, "2023-01-16"), (self.b, "2023-01-02"),
                                 (self.b, "2023-01-09")]))
        quiet = [(s.subject, s.date) for s in result.sessions if not s.session]
        self.assertEqual(sorted(quiet), [("Bank A", "2023-01-09"), ("Bank B", "2023-01-16")])
        self.assertEqual(result.remaining, 0)
        self.assertEqual(result.usage["calls"], 4)
        self.assertTrue(all(not s.calls for s in result.sessions if not s.session))
        self.assertIsNone(result.usage["input_tokens"])  # The custom harness reports no counters.
        resumed = self.run_with({})[1]
        self.assertEqual((resumed.usage["calls"], resumed.usage["total_cost_usd"]), (0, 0))
        with RecordStore(self.path) as db:
            check = db._db.execute("SELECT author_id FROM feature_checks").fetchall()
            self.assertEqual({row[0] for row in check}, {"feature-run/fake/no-new-documents"})

    def test_a_subject_is_shown_under_the_name_its_latest_visible_document_gives_it(self):
        self.source(self.a, "2023-01-05", company="bank a")       # The same name: nothing to add.
        self.source(self.a, "2023-01-12", company="Alpha Trust")  # The filer renamed, or another business now.
        self.source(self.a, "2023-01-20", company="Later Name")   # Published after the run's dates: never shown.
        harness, _, _ = self.run_with({})
        prompts = {(s, d): prompt for s, d, *_, prompt in harness.calls}
        self.assertIn(f"Subject: Bank A (Entity {self.a}).", prompts[(self.a, "2023-01-09")])
        self.assertIn(f"Subject: Bank A, named Alpha Trust on its latest document: one subject under both names "
                      f"(Entity {self.a}).", prompts[(self.a, "2023-01-16")])
        self.assertIn(f"Subject: Bank B (Entity {self.b}).", prompts[(self.b, "2023-01-16")])

    def test_a_session_is_given_the_definition_and_latest_value_it_would_otherwise_look_up(self):
        harness, _, _ = self.run_with({})
        prompts = {(s, d): prompt for s, d, *_, prompt in harness.calls}
        first, later = prompts[(self.a, "2023-01-02")], prompts[(self.a, "2023-01-09")]
        with RecordStore(self.path, as_of="2023-01-08") as db:
            definition = db.read_feature("runnable")
            earliest = _latest(db, definition.id, self.a)
        for prompt in (first, later):
            self.assertIn("Value type: number, min 0, max 1.", prompt)
            self.assertIn("Instructions:\nThe runnable share.", prompt)
            self.assertIn(f'"feature": "{definition.id}", "key": "runnable"', prompt)  # The write call, filled in.
            self.assertIn(f'"to_id": "{self.a}", "relation": "about"', prompt)
            # How to read a filing too long for one command, with nothing in the shell but `stated`.
            self.assertIn("`stated source-text SOURCE_ID --start-byte N --end-byte M` reads a range", prompt)
            self.assertIn("with no path or variable in front and no pipe", prompt)
            self.assertIn("Every document listed below is about the subject and was public by the cutoff", prompt)
        self.assertIn("Latest value about the subject: none", first)
        self.assertNotIn("`search-documents` is off", first)
        self.assertNotIn("stated confirm", first)
        self.assertIn(f"Latest value about the subject: Variable {earliest.id}, as of 2023-01-02, value 0.5", later)
        self.assertIn(f'"to_id": "{earliest.id}", "relation": "updates"', later)
        self.assertIn(f"stated confirm {earliest.id} --input -", later)

    def test_a_run_can_count_only_documents_of_named_forms_and_items(self):
        self.source(self.a, "2022-12-30", form="10-Q")
        self.source(self.a, "2022-12-31", form="8-K", items=["9.01"])
        self.source(self.a, "2023-01-05", form="8-K", items=["5.02", "9.01"])  # Not results: no session.
        self.source(self.a, "2023-01-12", form="8-K", items=["2.02", "9.01"])
        self.source(self.a, "2023-01-13", form="DEF 14A")  # Same interval as a counted 8-K.
        self.source(self.b, "2023-01-03", form="10-K")
        self.source(self.b, "2023-01-11", form="DEF 14A")
        harness, result, _ = self.run_with({}, skip_unchanged=True, forms=["10-Q", "10-K"], items=["2.02"])
        self.assertEqual(sorted((s, d) for s, d, *_ in harness.calls),
                         sorted([(self.a, "2023-01-02"), (self.a, "2023-01-16"), (self.b, "2023-01-02"),
                                 (self.b, "2023-01-09")]))
        quiet = {(s.subject, s.date): s.detail for s in result.sessions if not s.session}
        self.assertEqual(sorted(quiet), [("Bank A", "2023-01-09"), ("Bank B", "2023-01-16")])
        self.assertIn("of the forms and items this run counts", quiet[("Bank A", "2023-01-09")])
        self.assertEqual(result.remaining, 0)
        first = next(p for s, d, *_, p in harness.calls if (s, d) == (self.a, "2023-01-02"))
        self.assertIn("Filing of 2022-12-30", first)
        self.assertNotIn("Filing of 2022-12-31", first)
        later = next(p for s, d, *_, p in harness.calls if (s, d) == (self.a, "2023-01-16"))
        self.assertIn("Filing of 2023-01-12", later)
        self.assertNotIn("Filing of 2023-01-13", later)
        self.assertNotIn("Filing of 2023-01-05", later)  # Passed over on 2023-01-09, so not listed as new again.
        with self.assertRaisesRegex(ValueError, "need skip_unchanged"):
            self.run_with({}, items=["2.02"])
        with self.assertRaisesRegex(ValueError, "nonblank"):
            self.run_with({}, skip_unchanged=True, forms=[""])

    def test_filtered_prompt_continues_after_matches_with_the_same_cutoff_and_since(self):
        self.source(self.a, "2023-01-02", form="DEF 14A")
        self.source(self.a, "2023-01-04", form="8-K", items=["2.02"])
        self.source(self.a, "2023-01-05", form="8-K", items=["2.02"])
        self.source(self.a, "2023-01-06", form="DEF 14A")
        self.source(self.a, "2023-01-07", form="10-Q")
        self.source(self.a, "2023-01-12", form="DEF 14A")  # Later than the page being read.
        self.source(self.b, "2023-01-01", form="10-Q")
        with mock.patch.object(feature_runs, "NEW_DOCUMENTS", 2):
            harness, _, _ = self.run_with({}, skip_unchanged=True, forms="DEF 14A", items=["2.02"])
        prompts = {(s, d): prompt for s, d, *_, prompt in harness.calls}
        self.assertIn("No matching document", prompts[self.b, "2023-01-02"])
        prompt = prompts[self.a, "2023-01-09"]
        self.assertEqual(re.findall(r"Filing of ([\d-]+)", prompt), ["2023-01-06", "2023-01-05"])
        command = re.search(r"`stated (sources [^`]+)`", prompt).group(1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--db", str(self.path), "--as-of", "2023-01-09", "--read-only",
                                   *shlex.split(command)]), 0)
        page = json.loads(out.getvalue())
        self.assertEqual([row["published"] for row in page["records"]], ["2023-01-04"])
        self.assertFalse(page["has_more"])
        self.assertNotIn("next page", prompts[self.a, "2023-01-16"])

    def test_source_pages_count_only_matches_even_with_same_day_filings(self):
        for form in ("10-K", "8-K", "DEF 14A"):
            self.source(self.a, "2023-01-01", form=form)
        with RecordStore(self.path) as db:
            for offset, form in enumerate(("DEF 14A", "10-K")):
                page = db.sources_about(self.a, forms=["10-K", "DEF 14A"], limit=1, offset=offset)
                self.assertEqual([r.attributes["form"] for r in page.records], [form])
                self.assertEqual(page.has_more, offset == 0)
            for invalid in (-1, True, 2**63):
                with self.assertRaisesRegex(ValueError, "offset"):
                    db.sources_about(self.a, offset=invalid)
            with self.assertRaisesRegex(ValueError, "nonblank"):
                db.sources_about(self.a, items=[" "])

    def test_a_run_with_the_reranker_off_tells_its_sessions_search_is_off(self):
        with mock.patch.dict("os.environ", {"STATED_RERANKER": "0"}):
            self.assertIn("`search-documents` is off in this run", self.run_with({})[0].calls[0][-1])

    def test_a_session_is_told_which_documents_are_new(self):
        self.source(self.a, "2022-12-30")
        self.source(self.a, "2023-01-12")
        harness, _, _ = self.run_with({}, skip_unchanged=True)
        prompts = {(s, d): prompt for s, d, *_, prompt in harness.calls}
        first, later = prompts[(self.a, "2023-01-02")], prompts[(self.a, "2023-01-16")]
        self.assertIn("has no value yet", first)  # No reading to count from, so the latest documents are listed.
        self.assertIn("- 2022-12-30: Filing of 2022-12-30 (Source ", first)
        self.assertNotIn("2023-01-12", first)  # Not yet published at this cutoff.
        self.assertIn("published since these features were last read (2023-01-09)", later)
        self.assertIn("- 2023-01-12: Filing of 2023-01-12 (Source ", later)
        self.assertNotIn("Filing of 2022-12-30", later)  # Read before; only what is new is listed.
        self.assertIn("Read each of them before you write or confirm a value.", later)
        self.assertIn("No document about the subject is visible.", prompts[(self.b, "2023-01-02")])

    def test_a_session_with_no_new_document_is_told_so(self):
        self.source(self.a, "2022-12-30")
        harness, _, _ = self.run_with({})  # Every date gets a session, new document or not.
        prompt = next(p for s, d, *_, p in harness.calls if (s, d) == (self.a, "2023-01-09"))
        self.assertIn("No document about the subject has been published since these features were last read "
                      "(2023-01-02).", prompt)

    def test_sources_about_a_record_come_newest_first_as_the_cutoff_sees_them(self):
        for published in ("2023-01-05", "2022-12-30", "2023-01-12"):
            self.source(self.a, published)
        self.source(self.b, "2023-01-06")
        with RecordStore(self.path) as db:
            undated = db.create("Source", text="Undated note", author_id="setup")
            db.create_link(undated.id, self.a, "about", author_id="setup")
            dated = lambda page: [r.attributes.get("published") for r in page.records]
            self.assertEqual(dated(db.sources_about(self.a)), ["2023-01-12", "2023-01-05", "2022-12-30", None])
            self.assertEqual(dated(db.sources_about(self.a, since="2023-01-05")), ["2023-01-12"])
            page = db.sources_about(self.a, limit=2)
            self.assertEqual((dated(page), page.has_more), (["2023-01-12", "2023-01-05"], True))
            with self.assertRaisesRegex(ValueError, "since must be a date"):
                db.sources_about(self.a, since="January")
        with RecordStore(self.path, as_of="2023-01-06") as db:
            self.assertEqual(dated(db.sources_about(self.a)), ["2023-01-05", "2022-12-30"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--db", str(self.path), "sources", self.a, "--since", "2023-01-01", "--limit", "1"])
        listed = json.loads(out.getvalue())
        self.assertEqual(([r["published"] for r in listed["records"]], listed["has_more"]), (["2023-01-12"], True))

    def test_an_expired_reading_gets_a_session_without_a_new_document(self):
        self.source(self.a, "2022-12-30")
        with RecordStore(self.path, as_of="2023-01-02") as db:
            db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "reading",
                "attributes": {"key": "runnable", "feature": db.read_feature("runnable").id, "value": 0.5,
                               "expires": "2023-01-16"}}], links=[{"from_id": "v", "to_id": self.a, "relation": "about"}])
        # The check made without a session carries the expiry forward; the session confirms with none.
        harness = FakeHarness(self.path, {(self.a, "2023-01-16"): "confirm"})
        result = run_features(self.path, ["runnable"], [self.a], harness=harness, reading="session", end="2023-01-23")
        self.assertEqual([(s, d) for s, d, *_ in harness.calls], [(self.a, "2023-01-16")])
        self.assertEqual([(s.date, s.session) for s in result.sessions],
                         [("2023-01-09", False), ("2023-01-16", True), ("2023-01-23", False)])
        with RecordStore(self.path) as db:
            self.assertEqual([tuple(row) for row in db._db.execute("SELECT as_of, expires FROM feature_checks ORDER BY as_of")],
                             [("2023-01-09", "2023-01-16"), ("2023-01-16", None), ("2023-01-23", None)])

    def test_a_failed_date_stops_its_subject_and_the_run_resumes_from_it(self):
        harness, result, _ = self.run_with({(self.a, "2023-01-09"): "nothing",
                                            (self.b, "2023-01-02"): HarnessError("crashed")})
        self.assertEqual([(s, d) for s, d, *_ in harness.calls], [(self.a, "2023-01-02"), (self.a, "2023-01-09"),
                                                                  (self.b, "2023-01-02")])
        failed = [s for s in result.sessions if not s.done]
        self.assertEqual([(s.subject, s.date) for s in failed], [("Bank A", "2023-01-09"), ("Bank B", "2023-01-02")])
        self.assertIn("without a value or a check for runnable", failed[0].detail)
        self.assertIn("crashed", failed[1].detail)
        self.assertEqual(result.usage["failed_calls"], 1)  # A reply without a write is a successful call.
        self.assertEqual(result.remaining, 5)
        harness, result, _ = self.run_with({}, max_sessions=2)
        self.assertEqual([(s, d) for s, d, *_ in harness.calls], [(self.a, "2023-01-09"), (self.a, "2023-01-16")])
        self.assertEqual(result.remaining, 3)

    def test_a_usage_limit_is_waited_out_and_the_session_tried_again(self):
        script = {(self.a, "2023-01-02"): UsageLimit("limit reached", None)}
        harness = FakeHarness(self.path, script)
        original = harness.run

        def once(*args, **kwargs):
            if len(harness.calls) == 1 and script:
                script.clear()
            return original(*args, **kwargs)

        harness.run = once
        with mock.patch.object(feature_runs, "_sleep") as sleep:
            result = run_features(self.path, "runnable", [self.a], harness=harness, reading="session", end="2023-01-02")
        sleep.assert_called_once_with(feature_runs.RETRY_MINUTES * 60)
        self.assertEqual((len(harness.calls), result.sessions[0].done), (2, True))
        self.assertEqual([c.outcome for c in result.sessions[0].calls], ["limited", "ok"])
        self.assertEqual((result.usage["usage_limits"], result.usage["calls"]), (1, 2))

    def test_cli_reports_parallel_usage_without_mixing_subjects_or_inventing_totals(self):
        def respond(prompt, *, usage, **options):
            usage.update(input_tokens=10 if self.a in prompt else 20, total_cost_usd=0.05)
            if self.a in prompt:
                usage["output_tokens"] = 2
            return "No value written."

        output, errors = io.StringIO(), io.StringIO()
        with mock.patch("stated.harness.install_skills"), mock.patch("stated.harness.ClaudeCode.run", side_effect=respond), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(main(["--db", str(self.path), "run-features", "runnable", "--reading", "session", "--subject", self.a,
                                   "--subject", self.b, "--to", "2023-01-02", "--workers", "2"]), 0)
        summary = json.loads(output.getvalue())
        self.assertGreater(summary["elapsed_seconds"], 0)
        self.assertEqual(summary["remaining"], 2)
        usage = summary["usage"]
        self.assertEqual((usage["calls"], usage["input_tokens"], usage["total_cost_usd"]), (2, 30, 0.1))
        self.assertIsNone(usage["output_tokens"])
        calls = {row["subject_id"]: row["calls"][0] for row in map(json.loads, errors.getvalue().splitlines())}
        self.assertEqual((calls[self.a]["input_tokens"], calls[self.b]["input_tokens"]), (10, 20))
        self.assertAlmostEqual(usage["call_seconds"], sum(call["seconds"] for call in calls.values()))

    def test_codex_selects_a_full_session(self):
        with mock.patch("stated.harness.install_skills") as install, \
                mock.patch("stated.harness.Codex.run", return_value="No value written.") as run, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "run-features", "runnable", "--harness", "codex",
                                   "--subject", self.a, "--to", "2023-01-02"]), 0)
        install.assert_called_once()
        run.assert_called_once()

    def test_runs_take_workers_and_limits_in_range(self):
        for options in ({"workers": 0}, {"workers": 33}, {"max_sessions": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_with({}, **options)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(main(["--db", str(self.path), "--as-of", "2023-01-02", "run-features", "runnable",
                                   "--subject", self.a]), 1)
        self.assertIn("runs without a cutoff", json.loads(errors.getvalue())["error"])


if __name__ == "__main__":
    unittest.main()
