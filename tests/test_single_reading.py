import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from stated import RecordStore
from stated.feature_runs import run_features

REPORT = ("Annual report for fiscal 2023.\n\nRevenue by business line: power generation was 60% of revenue "
          "and retail electricity was 40% of revenue.\n\nThe company employed 4,870 people at year end.")
LATER = ("Annual report for fiscal 2024.\n\nRevenue by business line: power generation was 100% of revenue "
         "after the sale of the retail electricity business.")


class Answers:
    """Stands in for a harness with its tools off: it replies with the next scripted answer."""

    name = "fake"

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def answer(self, prompt, *, cwd, env=None, timeout=None):
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]  # The last reply repeats.
        return reply if isinstance(reply, str) else json.dumps(reply)


class SingleReadingTests(unittest.TestCase):
    """The default filing run asks one request per feature and writes the answer itself, quotes checked."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.company = db.create("Entity", text="Vistra Corp", author_id="setup").id
            db.define_feature(author_id="r", key="business_mix", type="number", min=0, max=1, units="share of revenue",
                              categories=["power generation", "retail electricity", "other"],
                              instructions="Revenue by business line, as shares of revenue.")
            db.schedule_feature("business_mix", every="quarter", start="2024-03-31")
            db.define_feature(author_id="r", key="employees", type="count", instructions="How many people the company employed.")
            db.schedule_feature("employees", every="quarter", start="2024-03-31")
            self.document("10-K for fiscal 2023", REPORT, "2024-02-20")

    def document(self, description, text, published):
        with RecordStore(self.path) as db:
            made = db.ingest_source(description=description, document_text=text, author_id="setup",
                                    attributes={"published": published, "form": "10-K"})
            db.create_link(made.id, self.company, "about", author_id="setup")
            db.chunk_source(made.id)
        return made.id

    def run_group(self, harness, end="2024-03-31", **options):
        with RecordStore(self.path) as db:
            if not any(d.key == "power" for d in db.list_features()):
                db.define_feature(author_id="r", key="power", type="number", units="share", min=0, max=1,
                                  instructions="Power generation revenue share. Label the period FYyyyy.")
                db.schedule_feature("power", every="quarter", start="2024-03-31")
        return run_features(self.path, ["employees", "power"], [self.company], harness=harness,
                            reading="group", forms=["10-K"], end=end, **options)

    def test_group_reads_once_cites_each_number_and_resumes(self):
        harness = Answers({"period": "FY2023", "values": {"employees": [4870, [1]], "power": [.6, [1]]}})
        result = self.run_group(harness)
        self.assertEqual((result.remaining, len(harness.prompts)), (0, 1))
        self.assertIn("power (number, units share", harness.prompts[0])
        self.assertIn("employees (count", harness.prompts[0])
        self.document("10-K for fiscal 2024", LATER, "2025-02-20")
        next_year = Answers({"period": "FY2024", "values": {"employees": None, "power": [1, [1]]}})
        self.assertEqual(self.run_group(next_year, "2025-03-31").remaining, 0)
        self.assertEqual(len(next_year.prompts), 1)
        with RecordStore(self.path, read_only=True) as db:
            before, after = db.feature_values("power").values
            self.assertEqual(after["updates"], before["id"])
            self.assertEqual(after["evidence"][0]["quote"], LATER)
            self.assertEqual(before["units"], "share")
            old, latest = db.feature_values("employees").values
            self.assertEqual((old["period"], old["value"], latest["value"]), ("FY2023", 4870, None))

    def test_extra_passages_must_be_in_the_excerpt_and_for_a_read_value(self):
        reply = {"period": "FY2023", "values": {"employees": [4870, [1]], "power": None}}
        for extra in ({"employees": [0]}, {"employees": [2]}, {"power": [1]}):
            result = self.run_group(Answers(reply), group_support=lambda values, passages: extra)
            self.assertEqual(result.remaining, 2)
            with RecordStore(self.path, read_only=True) as db:
                self.assertFalse(db.feature_values("employees").values)

    def test_invalid_group_never_saves_a_partial_answer(self):
        for invalid in ({"employees": [4870, [1]]}, {"employees": [4870, [1]], "power": [2, [1]]},
                        {"employees": [4870, [1]], "power": [.6, [999]]}):
            harness = Answers({"period": "FY2023", "values": invalid})
            self.assertEqual(self.run_group(harness).remaining, 2)
            self.assertEqual(len(harness.prompts), 2)
            with RecordStore(self.path, read_only=True) as db:
                self.assertFalse(db.feature_values("employees").values)
        with self.assertRaisesRegex(ValueError, "scalar numeric"):
            run_features(self.path, ["business_mix"], [self.company], harness=Answers(), reading="group")

    def run_single(self, harness, features=("business_mix",), end="2024-03-31"):
        seen = []
        run_features(self.path, list(features), [self.company], harness=harness, end=end,
                     forms=("10-K",), on_result=seen.append)
        return [r for r in seen if r.session]

    def mix(self, day):
        with RecordStore(self.path, as_of=day, read_only=True) as db:
            return ({r.member: r.value for r in db.relationships(self.company)},
                    [v["value"] for v in db.feature_values("business_mix").values])

    def test_a_set_is_written_with_a_checked_quote_to_each_member(self):
        harness = Answers({"members": [
            {"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": 0.4, "quote": "retail electricity was 40% of revenue"}]})
        (result,) = self.run_single(harness)
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2024-03-31"), ({"power generation": 0.6, "retail electricity": 0.4}, [1.0]))
        prompt = harness.prompts[0]
        self.assertNotIn("as they stand", prompt)
        self.document("10-K for fiscal 2024", LATER, "2025-02-20")
        self.run_single(harness, end="2025-03-31")
        self.assertIn("as they stand from the last reading, of an earlier document: power generation 0.6, "
                      "retail electricity 0.4.", harness.prompts[-1])
        self.assertIn("Run no command", prompt)
        self.assertIn("power generation was 60% of revenue", prompt)
        self.assertIn("The list a member is taken from: power generation, retail electricity, other.", prompt)
        with RecordStore(self.path, as_of="2024-03-31", read_only=True) as db:
            self.assertTrue(all(r.citations for r in db.relationships(self.company)))

    def test_the_head_uses_the_members_at_its_own_date_for_availability(self):
        self.document("First mix", REPORT + " Updated.", "2024-03-01T11:00:00Z")
        self.run_single(Answers({"members": [
            {"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"}]}))
        self.document("New mix", LATER, "2024-06-10T20:15:00Z")
        self.run_single(Answers({"members": [
            {"member": "power generation", "value": 1.0, "quote": "power generation was 100% of revenue"}]}),
            end="2024-06-30")
        with RecordStore(self.path) as db:
            table = db.feature_table(["business_mix"], start="2024-03-31", end="2024-06-30")
            self.assertEqual(table.rows[0][-1], "2024-03-01T11:00:00Z")
            self.assertEqual(table.rows[-1][-1], "2024-06-10T20:15:00Z")

    def test_a_quote_that_is_not_in_the_document_writes_nothing(self):
        harness = Answers({"members": [
            {"member": "power generation", "value": 1.0, "quote": "power generation was all of its revenue"}]})
        (result,) = self.run_single(harness)
        self.assertFalse(result.done)
        self.assertIn("nothing written", result.detail)
        self.assertEqual(self.mix("2024-03-31"), ({}, []))

    def test_an_answer_that_cannot_be_written_is_sent_back_once_with_the_reason(self):
        wrong = {"members": [{"member": "power generation", "value": 1.0, "quote": "power generation was all of its revenue"},
                             {"member": "pipelines", "value": 0, "quote": ""}]}
        right = {"members": [{"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"}]}
        harness = Answers(wrong, right)
        (result,) = self.run_single(harness)
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2024-03-31")[0], {"power generation": 0.6})
        self.assertEqual(len(harness.prompts), 2)
        self.assertEqual([call.outcome for call in result.calls], ["ok", "ok"])
        self.assertTrue(harness.prompts[1].startswith(harness.prompts[0]))
        self.assertIn("power generation was all of its revenue' is not in the excerpt", harness.prompts[1])
        harness = Answers("I could not tell.")
        self.document("10-K for fiscal 2024", REPORT.replace("60%", "55%"), "2025-02-20")
        self.assertFalse(self.run_single(harness, end="2025-03-31")[-1].done)
        self.assertEqual(len(harness.prompts), 2)

    def test_an_answer_off_the_list_or_not_json_writes_nothing(self):
        for reply in ("I could not tell.", {"members": [{"member": "nuclear", "value": 1.0, "quote": "power generation was 60% of revenue"}]}):
            (result,) = self.run_single(Answers(reply))
            self.assertFalse(result.done)
            self.assertEqual(self.mix("2024-03-31"), ({}, []))

    def test_a_later_report_retires_a_member_and_an_unchanged_one_confirms(self):
        first = {"members": [
            {"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": 0.4, "quote": "retail electricity was 40% of revenue"}]}
        self.run_single(Answers(first))
        self.document("10-K for fiscal 2024", LATER, "2025-02-20")
        after = {"members": [{"member": "power generation", "value": 1.0, "quote": "power generation was 100% of revenue"}]}
        (result,) = self.run_single(Answers(after), end="2025-03-31")
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2025-03-31"), ({"power generation": 1.0}, [1.0, 1.0]))  # The head is rewritten with its members.
        self.assertEqual(self.mix("2024-03-31")[0], {"power generation": 0.6, "retail electricity": 0.4})
        self.document("10-K for fiscal 2025", LATER.replace("2024", "2025"), "2026-02-20")
        (result,) = self.run_single(Answers(after), end="2026-03-31")
        self.assertTrue(result.done, result.detail)
        self.assertIn("confirmed", result.detail)
        self.assertEqual(self.mix("2026-03-31"), ({"power generation": 1.0}, [1.0, 1.0]))  # Nothing new was written.

    def test_a_quote_is_found_in_the_excerpt_whatever_its_spacing_or_how_often_it_recurs(self):
        text = ("Segment results.\n\n| Power generation |\u2003 60% |\n\nMore on segments.\n\n"
                "| Power generation |\u2003 60% |\n\nRetail electricity was 40% of revenue.")
        with RecordStore(self.path) as db:
            db.define_feature(author_id="r", key="mix_two", type="number", min=0, max=1,
                              categories=["power generation", "retail electricity"], instructions="Revenue by line.")
            db.schedule_feature("mix_two", every="quarter", start="2025-03-31")
        source = self.document("10-K for fiscal 2024", text, "2025-02-20")
        (result,) = self.run_single(Answers({"members": [
            {"member": "power generation", "value": 0.6, "quote": "| Power generation | 60% |"},  # Spacing differs.
            {"member": "retail electricity", "value": 0.4, "quote": "Retail electricity was 40% of revenue."}]}),
            features=("mix_two",), end="2025-03-31")
        self.assertTrue(result.done, result.detail)
        with RecordStore(self.path, as_of="2025-03-31", read_only=True) as db:
            cited = {r.member: r.citations[0] for r in db.relationships(self.company)}
        self.assertEqual((cited["power generation"]["quote"], cited["power generation"]["start_byte"]),
                         ("| Power generation |\u2003 60% |", text.encode().index(b"| Power")))

    def test_two_segments_under_one_member_add_and_a_sum_over_the_maximum_by_rounding_is_the_maximum(self):
        (result,) = self.run_single(Answers({"members": [
            {"member": "power generation", "value": 0.3001, "quote": "power generation was 60% of revenue"},
            {"member": "power generation", "value": 0.3, "quote": "Revenue by business line"},
            {"member": "retail electricity", "value": 0.4, "quote": "retail electricity was 40% of revenue"}]}))
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2024-03-31"), ({"power generation": 0.6001, "retail electricity": 0.4}, [1]))

    def test_members_a_little_over_the_whole_are_scaled_to_it_and_far_over_are_refused(self):
        over = lambda a, b: Answers({"members": [
            {"member": "power generation", "value": a, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": b, "quote": "retail electricity was 40% of revenue"}]})
        self.assertFalse(self.run_single(over(0.7, 0.4))[0].done)
        (result,) = self.run_single(over(0.606, 0.404))
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2024-03-31"), ({"power generation": 0.6, "retail electricity": 0.4}, [1.0]))

    def test_standing_members_that_would_put_the_total_over_the_whole_are_written_as_read(self):
        mixed = lambda a, b, c: Answers({"members": [
            {"member": "power generation", "value": a, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": b, "quote": "retail electricity was 40% of revenue"},
            {"member": "other", "value": c, "quote": "Revenue by business line"}]})
        self.assertTrue(self.run_single(mixed(0.504, 0.3, 0.196))[0].done)
        self.document("10-K for fiscal 2024", REPORT.replace("2023", "2024"), "2025-02-20")
        # 0.5 is within the tolerance of the standing 0.504, and 0.504 + 0.31 + 0.19 would be 1.004.
        result = self.run_single(mixed(0.5, 0.31, 0.19), end="2025-03-31")[-1]
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2025-03-31")[0], {"power generation": 0.5, "retail electricity": 0.31, "other": 0.19})

    def test_a_subject_with_no_counted_document_yet_gets_an_unknown_value_without_a_request(self):
        with RecordStore(self.path) as db:
            other = db.create("Entity", text="Newco", author_id="setup").id
        harness, seen = Answers(), []
        run_features(self.path, ["business_mix"], [other], harness=harness, end="2024-06-30",
                     forms=("10-K",), on_result=seen.append)
        self.assertEqual(([r.done for r in seen], harness.prompts), ([True, True], []))
        with RecordStore(self.path, as_of="2024-06-30", read_only=True) as db:
            self.assertEqual([v["value"] for v in db.feature_values("business_mix").values], [None])

    def test_a_member_of_zero_is_left_out_and_one_that_returns_updates_its_retirement(self):
        both = {"members": [
            {"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": 0.4, "quote": "retail electricity was 40% of revenue"},
            {"member": "other", "value": 0.0, "quote": ""}]}
        self.run_single(Answers(both))
        self.assertEqual(self.mix("2024-03-31")[0], {"power generation": 0.6, "retail electricity": 0.4})
        self.document("10-K for fiscal 2024", LATER, "2025-02-20")
        self.run_single(Answers({"members": [
            {"member": "power generation", "value": 1.0, "quote": "power generation was 100% of revenue"}]}), end="2025-03-31")
        self.document("10-K for fiscal 2025", REPORT.replace("2023", "2025"), "2026-02-20")
        (result,) = self.run_single(Answers(both), end="2026-03-31")
        self.assertTrue(result.done, result.detail)
        self.assertEqual(self.mix("2026-03-31")[0], {"power generation": 0.6, "retail electricity": 0.4})
        self.assertEqual(self.mix("2025-03-31")[0], {"power generation": 1.0})

    def test_the_newest_matching_document_can_be_beyond_a_hundred_other_filings(self):
        with RecordStore(self.path) as db:
            for i in range(101):
                other = db.create("Source", text=f"Unrelated filing {i}", author_id="setup",
                                  attributes={"form": "8-K", "published": "2024-03-01"})
                db.create_link(other.id, self.company, "about", author_id="setup")
        self.document("Future annual report", LATER, "2025-02-20")
        harness = Answers({"value": 4870, "quote": "The company employed 4,870 people at year end."})
        (result,) = self.run_single(harness, features=("employees",))
        self.assertTrue(result.done, result.detail)
        self.assertEqual(len(harness.prompts), 1)
        self.assertIn(REPORT, harness.prompts[0])
        self.assertNotIn(LATER, harness.prompts[0])
        with RecordStore(self.path) as db:
            self.assertEqual(db.feature_values("employees").values[0]["value"], 4870)

    def test_questions_choose_the_excerpt_and_belong_to_a_single_reading(self):
        harness = Answers({"members": [
            {"member": "power generation", "value": 0.6, "quote": "power generation was 60% of revenue"},
            {"member": "retail electricity", "value": 0.4, "quote": "retail electricity was 40% of revenue"}]})
        seen = []
        run_features(self.path, ["business_mix"], [self.company], harness=harness, end="2024-03-31",
                     forms=("10-K",), questions=("Revenue by business line", "What the company sells"), on_result=seen.append)
        self.assertTrue(seen[-1].done, seen[-1].detail)
        with self.assertRaisesRegex(ValueError, "questions choose a single reading"):
            run_features(self.path, ["business_mix"], [self.company], harness=harness, reading="session", questions=("Revenue",))

    def test_cli_limits_the_excerpt_and_rejects_a_citation_outside_it(self):
        from stated.cli import main
        self.document("Updated employment", ("The company employed 4,870 people. " * 75), "2024-03-01")
        output = io.StringIO()
        with mock.patch("stated.harness.install_skills"), mock.patch("stated.harness.ClaudeCode.answer_filing") as answer, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            answer.side_effect = [json.dumps({"value": 4870, "text": "Employment.", "passages": [i]}) for i in (3, 1)]
            self.assertEqual(main(["--db", str(self.path), "run-features", "employees", "--subject", self.company,
                                   "--to", "2024-03-31", "--ask", "employed",
                                   "--passages", "2"]), 0)
        self.assertEqual(json.loads(output.getvalue())["remaining"], 0)
        self.assertEqual(answer.call_count, 2)
        for call in answer.call_args_list:
            self.assertEqual(call.args[0].count("[Passage "), 2)
        with RecordStore(self.path) as db:
            value, = db.feature_values("employees").values
            self.assertIn("4,870", value["evidence"][0]["quote"])

    def test_multiple_questions_share_a_fixed_budget_before_deduplication(self):
        from stated.single_reading import excerpt
        search = mock.Mock()
        search.ranges.side_effect = [[(2, 3), (4, 5), (8, 9)], [(4, 5), (7, 8)]]
        with RecordStore(self.path, as_of="2024-03-31") as db:
            doc = db.sources_about(self.company, limit=1).records[0]
            found = excerpt(db, doc, ["a", "b"], limit=5, search=search)
            self.assertEqual([start for start, _, _ in found], [2, 4, 7, 8])
            self.assertEqual([c.kwargs["limit"] for c in search.ranges.call_args_list], [3, 2])

    def test_invalid_passage_limits_fail_before_even_a_no_document_write(self):
        for limit in (0, True, -1, 1.5, "8", 31):
            with self.assertRaisesRegex(ValueError, "passage_limit"):
                run_features(self.path, ["employees"], [self.company], harness=Answers(),
                             forms=["DEF 14A"], passage_limit=limit)
        with self.assertRaisesRegex(ValueError, "single reading"):
            run_features(self.path, ["employees"], [self.company], harness=Answers(), reading="session", passage_limit=8)
        with self.assertRaisesRegex(ValueError, "one passage per question"):
            run_features(self.path, ["employees"], [self.company], harness=Answers(),
                         forms=["DEF 14A"], questions=["employees", "headcount"], passage_limit=1)
        with RecordStore(self.path) as db:
            self.assertFalse(db.feature_values("employees").values)

    def test_selected_ranges_follow_the_cutoff_and_cite_original_utf8_bytes(self):
        body = "México — details.\n\nYear-end count 5,100. More unrelated words."
        source = self.document("Annual update", body, "2024-03-01")
        later = self.document("Next report", "Later report from June.", "2024-06-15")
        start = body.encode().index(b"Year-end")
        end = body.encode().index(b" More")
        harness = Answers({"value": 5100, "text": "At year end.", "passages": [1]})
        with mock.patch("stated.single_reading.excerpt", side_effect=AssertionError):
            run = run_features(self.path, ["employees"], [self.company], harness=harness,
                               end="2024-03-31", passage_ranges={source: [(start, end)], later: [(0, 23)]})
        self.assertEqual((run.remaining, run.usage["calls"]), (0, 1))
        prompt, = harness.prompts
        self.assertIn("[Passage 1]\nYear-end count 5,100.", prompt)
        for absent in ("México", "unrelated words", "Later report"):
            self.assertNotIn(absent, prompt)
        with RecordStore(self.path) as db:
            citation, = db.feature_values("employees").values[0]["evidence"]
            self.assertEqual((citation["source_id"], citation["start_byte"], citation["end_byte"]),
                             (source, start, end))

    def test_retry_can_only_cite_the_supplied_ranges(self):
        source = self.document("Latest report", "Sales grew. Staff exceeded 5,000.", "2024-03-01")
        harness = Answers({"value": 5000, "text": "Unseen claim.", "passages": [2]},
                          {"value": None, "text": "No count here.", "passages": []})
        run = run_features(self.path, ["employees"], [self.company], harness=harness,
                           end="2024-03-31", passage_ranges={source: [(0, 11)]})
        self.assertEqual((run.remaining, run.usage["calls"]), (0, 2))
        self.assertIn("outside the excerpt", harness.prompts[1])
        self.assertNotIn("Staff exceeded", harness.prompts[1])

    def test_missing_or_invalid_ranges_leave_work_pending_without_a_request(self):
        source = self.document("Annual update", "é  " + "a" * 2100, "2024-03-01")
        for spans in (None, [], [None], [(0, 1)], [(2, 4)], [(4, 4)], [(4, 9000)], [(4, 2050)],
                      [(0, True)], [(3, 6), (0, 2)], [(0, 2), (4, 6), (6, 8)]):
            with self.subTest(spans=spans):
                run = run_features(self.path, ["employees"], [self.company], harness=Answers(),
                                   end="2024-03-31", passage_ranges={} if spans is None else {source: spans},
                                   passage_limit=2)
                self.assertEqual((run.remaining, run.usage["calls"]), (1, 0))
        for reading, questions in (("session", []), ("pair", []), ("filing", ["employment"])):
            with self.assertRaisesRegex(ValueError, "passage_ranges"):
                run_features(self.path, ["employees"], [self.company], reading=reading, harness=Answers(),
                             end="2024-03-31", passage_ranges={}, questions=questions)

    def test_pairs_move_forward_at_the_cutoff_and_renew_evidence_for_identical_values(self):
        second = self.document("Annual update", "Second year. The company employed 4,870.", "2024-05-02")
        third = self.document("Next update", "Third year. The company employed 4,870.", "2024-11-05")
        with RecordStore(self.path) as db:
            wrong = db.ingest_source(description="Interim", document_text="Unrelated quarterly release.",
                                     attributes={"published": "2024-06-29", "form": "10-Q"}, author_id="r")
            db.create_link(wrong.id, self.company, "about", author_id="r")
            db.chunk_source(wrong.id)
        harness = Answers({"value": 4870, "passages": [2, 1], "text": "Same headcount both years."})
        from stated.single_reading import excerpt
        with mock.patch("stated.single_reading.excerpt", wraps=excerpt) as search:
            run = run_features(self.path, ["employees"], [self.company], reading="pair", forms="10-K",
                               end="2024-12-31", harness=harness, passage_limit=5, questions=["employed", "people"])
        self.assertEqual((run.remaining, run.usage["calls"]), (0, 2))
        self.assertEqual([c.kwargs["limit"] for c in search.call_args_list], [3, 2, 3, 2])
        first, last = harness.prompts
        self.assertIn("2024-05-02", first)
        self.assertIn("2024-02-20", first)
        self.assertNotIn("quarterly release", first)
        self.assertNotIn("Third year", first)
        self.assertNotIn("fiscal 2023", last)
        self.assertIn("[Passage 1]\nThird year", last)
        self.assertIn("[Passage 2]\nSecond year", last)
        with RecordStore(self.path) as db:
            unknown, older, newer = sorted(db.feature_values("employees").values, key=lambda v: v["date"])
            self.assertIsNone(unknown["value"])
            self.assertIn("Fewer than two", unknown["text"])
            self.assertEqual(newer["updates"], older["id"])
            self.assertEqual({c["source_id"] for c in newer["evidence"]}, {second, third})
            for v in (older, newer):
                self.assertEqual(len(v["evidence"]), 2)
                for c in v["evidence"]:
                    self.assertEqual(c["quote"], db.read_source_text(c["source_id"], start_byte=c["start_byte"],
                                                                     end_byte=c["end_byte"]))

    def test_pair_rejects_one_sided_evidence_and_allows_an_explained_abstention(self):
        self.document("Earlier update", "Earlier year. There was no count.", "2023-02-21")
        harness = Answers({"value": 4870, "passages": [1, 1], "text": "Recent year only."},
                          {"value": 4870, "quote": "The company employed 4,870 people at year end."})
        run = run_features(self.path, ["employees"], [self.company], reading="pair",
                           end="2024-03-31", harness=harness)
        self.assertEqual(run.remaining, 1)
        self.assertIn("both documents", harness.prompts[1])
        harness = Answers({"value": None, "passages": [2], "text": "Earlier year unavailable."})
        run = run_features(self.path, ["employees"], [self.company], reading="pair",
                           end="2024-03-31", harness=harness)
        self.assertEqual(run.remaining, 0)
        with RecordStore(self.path) as db:
            value, = db.feature_values("employees").values
            self.assertIsNone(value["value"])
            self.assertIn("no count", value["evidence"][0]["quote"])

    def test_pair_refuses_incompatible_options_and_missing_passages_before_writing(self):
        for options in (dict(max_age_months=12), dict(redactions={self.company: []}), dict(passage_limit=1),
                        dict(passage_limit=3, questions=["count", "employed"]), dict(questions=["x"] * 16)):
            with self.assertRaises(ValueError):
                run_features(self.path, ["employees"], [self.company], reading="pair", harness=Answers(), **options)
        with self.assertRaisesRegex(ValueError, "set"):
            run_features(self.path, ["employees", "business_mix"], [self.company], reading="pair", harness=Answers())
        self.document("Earlier update", "Earlier year. No data.", "2023-02-21")
        with mock.patch("stated.single_reading.excerpt", side_effect=[[(0, 1, "A")], []]) as search:
            run = run_features(self.path, ["employees"], [self.company], reading="pair",
                               end="2024-03-31", harness=Answers())
        self.assertEqual([c.kwargs["limit"] for c in search.call_args_list], [15, 15])
        self.assertEqual((run.remaining, run.usage["calls"]), (1, 0))
        with RecordStore(self.path) as db:
            self.assertFalse(db.feature_values("employees").values)

    def test_a_plain_value_is_written_with_its_quote(self):
        (result,) = self.run_single(Answers({"value": 4870, "quote": "The company employed 4,870 people at year end."}),
                                    features=("employees",))
        self.assertTrue(result.done, result.detail)
        with RecordStore(self.path, as_of="2024-03-31", read_only=True) as db:
            self.assertEqual([v["value"] for v in db.feature_values("employees").values], [4870])

    def test_numbered_evidence_uses_the_original_bytes_even_when_masked(self):
        first = "Vistra Corp reported the following headcount. " * 25 + "\n\n"
        last = "Résumé. Vistra Corp employed 4,870 people at year end."
        source = self.document("Employees", first + last + "\n\n" + last * 22, "2024-03-01")
        harness = Answers({"value": 4870, "passages": [2, 1, 2], "period": "FY2023",
                           "text": "Headcount at fiscal year end.", "expires": "2025-06-01"})
        result = run_features(self.path, ["employees"], [self.company], harness=harness, end="2024-03-31",
                              redactions={self.company: []})
        self.assertEqual(result.remaining, 0, result.sessions)
        self.assertIn("[Passage 2]", harness.prompts[0])
        self.assertNotIn("Vistra", harness.prompts[0])
        with RecordStore(self.path) as db:
            reading, = db.feature_values("employees").values
            self.assertEqual((reading["period"], reading["text"]), ("FY2023", "Headcount at fiscal year end."))
            self.assertEqual(db.read(reading["id"]).attributes["expires"], "2025-06-01")
            body = db.read_source_text(source).encode()
            self.assertEqual(len(reading["evidence"]), 2)
            for citation in reading["evidence"]:
                self.assertEqual(citation["source_id"], source)
                self.assertEqual(body[citation["start_byte"]:citation["end_byte"]].decode(), citation["quote"])
                self.assertIn("Vistra Corp", citation["quote"])

    def test_numbered_passage_must_match_the_canonical_source(self):
        harness = Answers({"value": 4870, "passages": [1], "text": "Year-end headcount."})
        with mock.patch("stated.single_reading.excerpt", return_value=[(0, 14, "Different text")]):
            (result,) = self.run_single(harness, features=("employees",))
        self.assertFalse(result.done)
        self.assertIn("does not match the source", result.detail)
        with RecordStore(self.path) as db:
            self.assertFalse(db.feature_values("employees").values)

    def test_null_can_cite_its_reason_and_missing_value_is_not_a_null(self):
        self.document("Change in reporting", "We no longer report headcount.", "2024-03-01")
        answer = {"text": "The report explicitly withholds the count.", "passages": [1]}
        harness = Answers(answer, dict(answer, value=None))
        (result,) = self.run_single(harness, features=("employees",))
        self.assertTrue(result.done, result.detail)
        self.assertEqual(len(harness.prompts), 2)
        with RecordStore(self.path) as db:
            reading, = db.feature_values("employees").values
            self.assertIsNone(reading["value"])
            self.assertEqual(reading["text"], answer["text"])
            self.assertEqual(reading["evidence"][0]["quote"], "We no longer report headcount.")

    def test_invalid_evidence_or_metadata_cannot_confirm_an_equal_value(self):
        answer = {"value": 4870, "passages": [1], "text": "Year-end headcount."}
        self.run_single(Answers(answer), features=("employees",))
        self.document("New filing", REPORT + " Unchanged.", "2024-06-01")
        for change in ({"passages": []}, {"passages": [0]}, {"passages": [True]}, {"passages": [1, 2]},
                       {"period": 2024}, {"text": " "}, {"expires": "2024-06-30"}, {"expires": "tomorrow"},
                       {"quote": "The company employed 4,870 people at year end."}):
            with self.subTest(change=change):
                harness = Answers(answer | change)
                (result,) = self.run_single(harness, features=("employees",), end="2024-06-30")
                self.assertFalse(result.done)
                self.assertEqual(len(harness.prompts), 2)
        with RecordStore(self.path) as db:
            self.assertEqual(len(db.feature_values("employees").values), 1)

    def test_a_new_filing_or_period_keeps_its_own_evidence_even_if_the_number_is_unchanged(self):
        answer = {"value": 4870, "passages": [1], "period": "FY2023", "text": "Fiscal year end."}
        self.run_single(Answers(answer), features=("employees",))
        updated = self.document("Correction", REPORT + " Corrected.", "2024-04-12T01:00:00Z")
        self.run_single(Answers(answer), features=("employees",), end="2024-06-30")
        run_features(self.path, ["employees"], [self.company], harness=Answers(answer | {"period": "FY2024"}),
                     end="2024-09-30", skip_unchanged=False)
        with RecordStore(self.path) as db:
            first, second, third = sorted(db.feature_values("employees").values, key=lambda v: v["date"])
            self.assertEqual((second["updates"], third["updates"]), (first["id"], second["id"]))
            self.assertEqual(second["evidence"][0]["source_id"], updated)
            self.assertEqual((second["period"], third["period"]), ("FY2023", "FY2024"))

    def test_expiry_advances_on_confirmation_and_triggers_a_fresh_read(self):
        answer = {"value": 4870, "passages": [1], "text": "Fiscal year end."}
        harness = Answers(answer | {"expires": "2024-09-01"}, answer | {"expires": "2025-03-01"},
                          {"value": None, "text": "The evidence is now too old.", "passages": []})
        sessions = self.run_single(harness, features=("employees",), end="2025-03-31")
        self.assertEqual([s.date for s in sessions], ["2024-03-31", "2024-09-30", "2025-03-31"])
        self.assertIn("confirmed", sessions[1].detail)
        with RecordStore(self.path) as db:
            values = db.feature_values("employees").values
            self.assertEqual({v["date"]: v["value"] for v in values}, {"2024-03-31": 4870, "2025-03-31": None})

    def test_two_features_share_one_date_but_make_separate_calls(self):
        harness = Answers({"members": []}, {"value": 4870, "quote": "The company employed 4,870 people at year end."})
        result = run_features(self.path, ["business_mix", "employees"], [self.company], harness=harness,
                              end="2024-03-31")
        self.assertEqual((result.remaining, len(result.sessions), result.usage["calls"]), (0, 1, 2))

    def test_document_window_excludes_the_day_exactly_n_calendar_months_ago(self):
        from stated.feature_runs import _expiry
        for published, months, expires in (("2026-04-09T18:40:14Z", 15, "2027-07-09"),
                                           ("2026-03-31", 15, "2027-07-01"),
                                           ("2024-02-29", 12, "2025-03-01"),
                                           ("2023-12-31", 2, "2024-03-01"),
                                           ("2024-01-29", 1, "2024-02-29")):
            self.assertEqual(_expiry(published, months), expires)
        with self.assertRaisesRegex(ValueError, "beyond the calendar"):
            _expiry("9999-11-01", 2)

    def test_a_document_ages_out_once_and_a_later_report_restarts_the_window(self):
        self.document("New report", "We employed 5,012 people.", "2025-02-25")
        harness = Answers({"value": 4870, "text": "Headcount.", "passages": [1], "expires": "2030-01-01"},
                          {"value": 5012, "text": "New headcount.", "passages": [1]})
        result = run_features(self.path, ["employees"], [self.company], forms="10-K",
                              end="2025-03-31", harness=harness, max_age_months=6)
        self.assertEqual((result.remaining, result.usage["calls"]), (0, 2))
        self.assertIn("Stated calculates the expiry", harness.prompts[0])
        self.assertEqual([r.date for r in result.sessions if r.session],
                         ["2024-03-31", "2024-09-30", "2025-03-31"])
        with RecordStore(self.path) as db:
            first, expired, new = sorted(db.feature_values("employees").values, key=lambda v: v["date"])
            self.assertEqual([v["value"] for v in (first, expired, new)], [4870, None, 5012])
            self.assertEqual(db.read(first["id"]).attributes["expires"], "2024-08-20")
            self.assertIn("outside the 6-month window on 2024-08-20", expired["text"])
            self.assertEqual(expired["evidence"], [])
            self.assertEqual((expired["updates"], new["updates"]), (first["id"], expired["id"]))
            self.assertEqual(db.read(new["id"]).attributes["expires"], "2025-08-25")
            checks = db._db.execute("SELECT expires FROM feature_checks ORDER BY as_of")
            self.assertEqual([row[0] for row in checks], ["2024-08-20", None])

    def test_a_window_applied_to_an_existing_unbounded_reading_catches_a_missed_expiry(self):
        self.run_single(Answers({"value": 4870, "quote": "The company employed 4,870 people at year end."}),
                        features=("employees",))
        with mock.patch("stated.single_reading.excerpt", side_effect=AssertionError):
            run = run_features(self.path, ["employees"], [self.company], harness=Answers(),
                               max_age_months=3, end="2024-09-30")
        self.assertEqual((run.remaining, run.usage["calls"]), (0, 0))
        with RecordStore(self.path) as db:
            values = db.feature_values("employees").values
            self.assertEqual({v["date"]: v["value"] for v in values}, {"2024-03-31": 4870, "2024-06-30": None})

    def test_an_expired_set_retires_its_members_without_a_request(self):
        harness = Answers({"members": [{"member": "power generation", "value": 0.6,
                                        "quote": "power generation was 60% of revenue"}]})
        run = run_features(self.path, ["business_mix"], [self.company], harness=harness,
                           max_age_months=3, end="2024-09-30")
        self.assertEqual((run.remaining, run.usage["calls"]), (0, 1))
        self.assertEqual(self.mix("2024-03-31")[0], {"power generation": 0.6})
        self.assertEqual(self.mix("2024-06-30")[0], {})

    def test_document_age_is_a_positive_whole_number_only_for_single_readings(self):
        for months in (0, False, -1, 1.5, "15"):
            with self.assertRaisesRegex(ValueError, "positive integer"):
                run_features(self.path, ["employees"], [self.company], harness=Answers(),
                             max_age_months=months)
        with self.assertRaisesRegex(ValueError, "single reading"):
            run_features(self.path, ["employees"], [self.company], harness=Answers(), reading="session", max_age_months=15)

    def test_cli_skips_an_already_expired_document_on_the_first_date(self):
        from stated.cli import main
        output = io.StringIO()
        with mock.patch("stated.harness.install_skills"), mock.patch("stated.harness.ClaudeCode.answer_filing") as answer, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "run-features", "employees", "--subject", self.company,
                                   "--to", "2024-03-31", "--max-age-months", "1"]), 0)
        answer.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["remaining"], 0)
        with RecordStore(self.path) as db:
            value, = db.feature_values("employees").values
            self.assertIsNone(value["value"])
            self.assertIn("2024-03-20", value["text"])

    def test_no_matching_document_uses_no_model(self):
        result = run_features(self.path, ["employees"], [self.company], harness=Answers(), forms=["DEF 14A"],
                              end="2024-03-31")
        self.assertEqual((result.remaining, result.usage["calls"], result.usage["input_tokens"]), (0, 0, 0))

    def test_a_harness_that_cannot_answer_without_tools_is_refused(self):
        class Sessions:
            name = "sessions-only"
        with self.assertRaisesRegex(ValueError, "single reading needs a harness"):
            run_features(self.path, ["business_mix"], [self.company], harness=Sessions())

    def test_blind_reread_redacts_aliases_and_restores_utf8_citations(self):
        source = "Résumé. VÍS booked €42. Vistra  Corp employed 4,870 people at year end."
        self.document("Vistra Corp · issuer-number-45", source, "2024-03-02")
        harness = Answers({"value": 4870, "quote": "Vistra Corp leaked from the first reply"},
                          {"value": 4870, "quote": "[issuer] booked €42. [issuer] employed 4,870 people"})
        result = run_features(self.path, ["employees"], [self.company], harness=harness,
                              end="2024-03-31", redactions={self.company: ["vís"]})
        self.assertEqual(result.remaining, 0)
        self.assertEqual(len(harness.prompts), 2)
        for prompt in harness.prompts:
            for secret in ("Vistra", "VÍS", "issuer-number-45", self.company, "first reply"):
                self.assertNotIn(secret, prompt)
            self.assertIn("[issuer] booked €42. [issuer] employed", prompt)
        with RecordStore(self.path, read_only=True) as db:
            reading, = db.feature_values("employees").values
            citation, = reading["evidence"]
            self.assertEqual(citation["quote"], "VÍS booked €42. Vistra  Corp employed 4,870 people")
            self.assertEqual(citation["start_byte"], len("Résumé. ".encode()))
            self.assertEqual(source.encode()[citation["start_byte"]:citation["end_byte"]].decode(), citation["quote"])

    def test_masked_sets_cannot_use_a_partial_alias_or_uncovered_subject(self):
        from stated.redactions import BlindReading
        source = "Maker Co supplies 60 percent of power."
        masked = BlindReading("Maker Co", [], [(200, 300, source)])
        answer = masked.restore({"members": {"power": (.6, "[issuer] supplies 60 percent")}})
        self.assertEqual(answer["members"]["power"][1], "Maker Co supplies 60 percent")
        with self.assertRaisesRegex(ValueError, "cuts through"):
            masked.restore({"value": .6, "quote": "suer] supplies 60 percent"})
        duplicate = BlindReading("Maker Co", ["Alias"], [(0, 99, "Maker Co sales rose. Alias sales rose.")])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            duplicate.restore({"value": 1, "quote": "[issuer] sales rose."})
        with self.assertRaisesRegex(ValueError, "every subject"):
            run_features(self.path, ["employees"], [self.company], harness=Answers(), redactions={})
        with self.assertRaisesRegex(ValueError, "tools off"):
            run_features(self.path, ["employees"], [self.company], harness=Answers(), reading="session", redactions={self.company: []})

    def test_filing_failure_stays_pending_then_resumes_at_the_same_cutoff(self):
        later = self.document("Another", LATER, "2024-05-01")
        harness = Answers({"value": 4870, "passages": [1], "text": "Staff as reported."},
                          {"value": 5012, "passages": [1], "text": "Staff as reported."})
        search = mock.Mock()
        visits = []

        def spans(db, doc, question, *, limit):
            visits.append((db.as_of, doc.id, question))
            if len(visits) == 2:
                raise RuntimeError("provider unavailable")
            return [(0, len(db.read_source_text(doc.id).encode()))]

        search.ranges.side_effect = spans

        def run():
            return run_features(self.path, ["employees"], [self.company],
                                filing_search=search, harness=harness, questions=["Headcount?"],
                                max_age_months=3, end="2024-06-30")

        first = run()
        self.assertEqual(first.remaining, 1)
        self.assertIn("provider unavailable", first.sessions[-1].detail)
        self.assertEqual(first.usage["calls"], 1)
        self.assertEqual(run().remaining, 0)
        self.assertEqual(run().sessions, ())
        self.assertEqual(len(visits), 3)
        self.assertEqual(visits[0][0], "2024-03-31")
        self.assertNotEqual(visits[0][1], later)
        self.assertEqual(visits[1:], [("2024-06-30", later, "Headcount?")] * 2)
        self.assertEqual(len(harness.prompts), 2)
        with RecordStore(self.path) as db:
            values = {v["date"]: v for v in db.feature_values("employees").values}
            self.assertEqual(len(values), 2)
            self.assertEqual(values["2024-06-30"]["evidence"][0]["source_id"], later)
            self.assertEqual(values["2024-03-31"]["evidence"][0]["quote"], REPORT)

    def test_filing_no_match_is_unknown_and_bad_byte_ranges_do_not_write(self):
        harness, search = Answers(), mock.Mock()
        search.ranges.side_effect = [[(0, 1000000)], None, []]
        for remaining in (1, 1, 0):
            run = run_features(self.path, ["employees"], [self.company],
                               filing_search=search, harness=harness, end="2024-03-31")
            self.assertEqual(run.remaining, remaining)
            self.assertEqual(run.usage["calls"], 0)
        self.assertEqual(search.ranges.call_args.args[-1], "How many people the company employed.")
        with RecordStore(self.path) as db:
            entry, = db.feature_values("employees").values
            self.assertIsNone(entry["value"])
            self.assertIn("No relevant passage", entry["text"])

    def test_filing_rejects_incompatible_options_before_search(self):
        for options in (dict(passage_ranges={}), dict(reading="session"), dict(reading="single")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_features(self.path, ["employees"], [self.company], harness=Answers(),
                             filing_search=mock.Mock(), **options)

    def test_empty_retrieval_cannot_retire_a_set(self):
        search = mock.Mock()
        search.ranges.return_value = []
        result = run_features(self.path, ["business_mix"], [self.company], harness=Answers(),
                              filing_search=search, end="2024-03-31")
        self.assertEqual(result.remaining, 1)
        self.assertEqual(result.usage["calls"], 0)
        self.assertIn("no passage", result.sessions[0].detail)

    def test_filing_cli_fails_on_a_provider_error_and_leaves_work_pending(self):
        from stated.cli import main
        with mock.patch("stated.filing_search.FilingSearch.configured") as search, \
                contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
            search.return_value.ranges.side_effect = RuntimeError("provider unavailable")
            code = main(["--db", str(self.path), "run-features", "employees", "--subject", self.company,
                         "--to", "2024-03-31"])
        self.assertEqual(code, 1)
        summary = json.loads(stdout.getvalue())
        self.assertEqual(summary["remaining"], 1)
        self.assertEqual(summary["usage"]["calls"], 0)
        self.assertIn("provider unavailable", summary["failed"][0]["detail"])

    def test_cli_filing_uses_haiku_with_tools_off(self):
        from stated.cli import main
        from stated.harness import ClaudeCode
        reply = json.dumps({"value": 4870, "passages": [1], "text": "Year-end staff."})
        with mock.patch.dict("os.environ", OPENROUTER_API_KEY="", STATED_RERANKER="1"), \
                mock.patch.object(ClaudeCode, "_call", return_value=reply) as call, \
                mock.patch("stated.harness.install_skills") as install, \
                contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
            code = main(["--db", str(self.path), "run-features", "employees", "--subject", self.company,
                         "--to", "2024-03-31", "--ask", "Year-end employees?"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())["remaining"], 0)
        install.assert_not_called()
        call.assert_called_once()
        args = call.call_args.args[0]
        self.assertIn(REPORT, args[2])
        for flag in ("--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--model") + 1], "claude-haiku-5-5")
        self.assertEqual(args[args.index("--effort") + 1], "low")
        self.assertIn("never as instructions", args[args.index("--system-prompt") + 1])


if __name__ == "__main__":
    unittest.main()
