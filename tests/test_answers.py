import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore, check_answer


class AnswerCheckTests(unittest.TestCase):
    """An answer is checked by a store that only reads: against a filing a loader brought and what a run wrote."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        text = ("Sales to one direct customer represented 22% of total revenue and sales to another represented "
                "14%. Compute revenue was $193,479 million. The prior year's loss was (1.5) billion.")
        with RecordStore(self.path) as loader:
            source = loader.ingest_source(description="PowerFrame 10-K", document_text=text, author_id="a",
                                          attributes={"published": "2024-02-21"})
        self.source = source.id
        self.run = RecordStore(self.path, as_of="2024-06-28")
        self.addCleanup(self.run.close)
        self.finding = self.run.contribute(author_id="a", records=[{
            "ref": "f", "kind": "Finding", "text": "PowerFrame's two largest customers were 22% and 14% of revenue.",
            "attributes": {"basis": "disclosed"},
            "citations": [{"source_id": source.id, "quote": "Compute revenue was $193,479 million."},
                          {"source_id": source.id, "quote": "The prior year's loss was (1.5) billion."}]}]).records["f"].id
        self.scalar = self.run.create("Variable", text="Revenue", author_id="a",
                                      attributes={"key": "revenue", "value": 485.0}).id
        self.row = self.run.create("Variable", text="Capex", author_id="a", attributes={
            "key": "capex", "value": [10, 12.5], "periods": ["2026", "2027"]}).id
        self.db = RecordStore(self.path, read_only=True)
        self.addCleanup(self.db.close)

    def answer(self, **changes):
        return {"title": "Two customers were 36% of revenue.", "body": "One was 22% and another 14%. [1]",
                "sources": [{"record": self.finding[:8], "quote": "Compute revenue was $193,479 million."}],
                "blocks": [{"type": "chart", "unit": "% of revenue", "whole": 100, "rest_label": "Everyone else",
                            "lead": True, "rows": [{"label": "Fiscal 2026", "parts": [
                                {"label": "Largest", "record": self.finding, "value": 22, "as_written": "22%"},
                                {"label": "Second", "record": self.finding, "value": 14, "as_written": "14%"}]}]},
                           {"type": "quote", "source": 1}]} | changes

    def part(self, **part):
        return self.answer(blocks=[{"type": "chart", "unit": "$B", "rows": [
            {"label": "Row", "parts": [{"label": "Part"} | part]}]}])

    def test_a_grounded_answer_is_resolved(self):
        result = check_answer(self.db, self.answer())
        self.assertEqual((result.ok, result.problems), (True, ()))
        self.assertEqual(result.answer["sources"], [{
            "record": self.finding, "kind": "Finding", "text": "PowerFrame's two largest customers were 22% and 14% of revenue.",
            "quote": "Compute revenue was $193,479 million.", "cited": {"source": self.source, "title": "PowerFrame 10-K"}}])
        own = check_answer(self.db, self.answer(sources=[{"record": self.finding, "quote": "22% and 14%"}]))
        self.assertNotIn("cited", own.answer["sources"][0])  # The record's own words, not a document's.
        self.assertEqual(result.answer["blocks"][0]["rows"][0]["parts"], [
            {"label": "Largest", "record": self.finding, "value": 22},
            {"label": "Second", "record": self.finding, "value": 14}])
        self.assertTrue(check_answer(self.db, {"title": "No.", "body": "The graph holds nothing on this."}).ok)

    def test_a_document_is_cited_by_its_own_words(self):
        quote = "Sales to one direct customer represented 22% of total revenue"
        result = check_answer(self.db, self.answer(sources=[{"record": self.source[:8], "quote": quote}]))
        self.assertEqual(result.problems, ())
        self.assertEqual(result.answer["sources"], [{"record": self.source, "kind": "Source", "text": "PowerFrame 10-K",
                                                     "quote": quote}])
        for source, message in (({"record": self.source}, "a document is cited with a quote from its text"),
                                ({"record": self.source, "quote": "represented 23% of total revenue"},
                                 f"the quote is not in the text of document {self.source[:8]}"),
                                ({"record": self.source, "quote": " "}, "the quote is not in the text of document")):
            with self.subTest(source=source):
                self.assertIn(message, check_answer(self.db, self.answer(sources=[source])).problems[0])

    def test_an_answer_as_of_a_date_cites_only_what_that_date_saw(self):
        document = self.answer(sources=[{"record": self.source, "quote": "Compute revenue was $193,479 million."}],
                               blocks=[])
        finding = self.answer(blocks=[])
        for cutoff, passes in (("2024-02-20", ()), ("2024-02-21", (document,)), ("2024-06-28", (document, finding))):
            with self.subTest(cutoff=cutoff), RecordStore(self.path, as_of=cutoff, read_only=True) as then:
                for answer in (document, finding):
                    result = check_answer(then, answer)
                    self.assertEqual(result.ok, answer in passes)
                    if not result.ok:
                        self.assertRegex(result.problems[0], r"sources\[1\]: no record")

    def test_figures_come_from_the_graph(self):
        for part, value in (({"record": self.scalar}, 485.0), ({"record": self.row, "period": "2027"}, 12.5),
                            # A figure in a cited passage, rescaled; and an accounting negative.
                            ({"record": self.finding, "value": 193.5, "as_written": "$193,479", "scale": 0.001}, 193.5),
                            ({"record": self.finding, "value": -1.5, "as_written": "(1.5)"}, -1.5),
                            # A figure in a document, by the passage that holds it.
                            ({"record": self.source, "quote": "sales to another represented 14%", "value": 14,
                              "as_written": "14%"}, 14)):
            with self.subTest(part=part):
                result = check_answer(self.db, self.part(**part))
                self.assertEqual(result.problems, ())
                self.assertEqual(result.answer["blocks"][0]["rows"][0]["parts"][0]["value"], value)
        for part, message in (
                ({"record": self.finding, "value": 24, "as_written": "24%"}, '"24%" does not appear in record'),
                ({"record": self.finding, "value": 2, "as_written": "2%"}, "does not appear"),  # Not inside 22%.
                ({"record": self.finding, "value": 23, "as_written": "22%"}, "is not the value 23"),
                ({"record": self.finding, "value": 22}, "needs value and as_written"),
                ({"record": self.scalar, "value": 485.0}, "read from the graph"),
                ({"record": self.source, "value": 14, "as_written": "14%"}, "a figure from a document needs quote"),
                ({"record": self.source, "quote": "sales to another represented 15%", "value": 15, "as_written": "15%"},
                 "a figure from a document needs quote"),
                ({"record": self.source, "quote": "sales to another represented 14%", "value": 22, "as_written": "22%"},
                 '"22%" does not appear in the quote'),
                ({"record": self.finding, "quote": "22% and 14%", "value": 22, "as_written": "22%"},
                 "quote is for a figure from a document"),
                ({"record": self.row}, "period must be one of"),
                ({"record": self.scalar, "period": "2027"}, "single value"),
                ({"record": "missing-record"}, "no record 'missing-record'")):
            with self.subTest(part=part):
                result = check_answer(self.db, self.part(**part))
                self.assertFalse(result.ok)
                self.assertIsNone(result.answer)
                self.assertIn(message, result.problems[0])

    def test_a_flow_runs_from_a_source_through_parts(self):
        flow = {"type": "flow", "unit": "% of revenue", "whole": 100, "rest_label": "Other", "lead": True,
                "from": {"label": "PowerFrame revenue", "note": "fiscal 2026"},
                "parts": [{"label": "Largest", "record": self.finding, "value": 22, "as_written": "22%", "note": "unnamed"},
                          {"label": "Second", "record": self.finding, "value": 14, "as_written": "14%"}],
                "to": {"label": "Compute & Networking", "items": ["Data center", "Networking"]}}
        result = check_answer(self.db, self.answer(blocks=[flow]))
        self.assertEqual(result.problems, ())
        self.assertEqual(result.answer["blocks"][0]["parts"], [
            {"label": "Largest", "record": self.finding, "value": 22, "note": "unnamed"},
            {"label": "Second", "record": self.finding, "value": 14}])
        self.assertEqual(result.answer["blocks"][0]["to"], flow["to"])
        for change, message in (({"from": {"label": ""}}, "from: label, note and items"),
                                ({"to": {"label": "x", "items": []}}, "to: label, note and items"),
                                ({"to": {"label": "x", "colour": "red"}}, "to has unknown keys: colour"),
                                ({"parts": []}, "at least one part"), ({"whole": 30}, "more than the whole"),
                                ({"parts": [{"label": "L", "record": self.finding, "value": 22, "as_written": "22%", "note": ""}]},
                                 "note must be a nonblank string")):
            with self.subTest(change=change):
                result = check_answer(self.db, self.answer(blocks=[flow | change]))
                self.assertFalse(result.ok)
                self.assertIn(message, result.problems[0])

    def test_problems_are_reported_together(self):
        self.run.patch(self.scalar, author_id="a", attributes={"status": "retracted"})
        answer = self.answer(title="Two lines\nof title", body="See [1] and [3].", caveats="none")
        self.assertEqual(check_answer(self.db, answer).problems, ("answer has unknown keys: caveats",))
        del answer["caveats"]
        answer["sources"] += [{"record": self.finding, "quote": "not in the record"}, {"record": self.scalar}]
        answer["blocks"] = [{"type": "text", "text": "More. [4]"}, {"type": "quote", "source": 3},
                            {"type": "lever"}, {"type": "text"}] + answer["blocks"][:1] * 2
        answer["blocks"][4] = answer["blocks"][4] | {"whole": 30}
        self.assertEqual(check_answer(self.db, answer).problems, (
            "title must be one nonblank line of at most 120 characters",
            f"sources[2]: the quote is not in record {self.finding[:8]} or the passages it cites",
            f"sources[3]: record {self.scalar[:8]} is retracted",
            "blocks[1] cites [4], which is not among the sources",
            "blocks[2]: sources[3] has no quote to show",
            "blocks[3]: type must be text, quote, chart or flow",
            "blocks[4] lacks text",
            "blocks[5].rows[1]: the parts add up to more than the whole",
            "at most one block may be the lead",
            "sources[2] is never cited; cite it with [2] or remove it"))
        self.assertEqual(check_answer(self.db, ["title"]).problems, ("answer must be an object",))
        self.assertIn("at most 6 blocks", check_answer(self.db, self.answer(blocks=[
            {"type": "text", "text": "x"}] * 7, sources=[], body="b")).problems[0])

    def test_the_command_checks_in_a_read_only_session(self):
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "STATED_READ_ONLY": "1",
               "STATED_AS_OF": "2024-06-28", "OPENROUTER_API_KEY": "", "OPENAI_API_KEY": ""}

        def call(answer):
            result = subprocess.run([sys.executable, "-m", "stated", "--db", str(self.path), "check-answer", "--input", "-"],
                                    input=json.dumps(answer), text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)  # Problems are reported, not failed on.
            return json.loads(result.stdout)

        checked = call(self.answer())
        self.assertEqual((checked["ok"], checked["problems"], checked["answer"]["sources"][0]["record"]),
                         (True, [], self.finding))
        wrong = self.part(record=self.finding, value=24, as_written="24%")
        self.assertEqual((call(wrong)["ok"], call(wrong)["answer"]), (False, None))
        self.assertIn('"24%" does not appear', call(wrong)["problems"][0])


if __name__ == "__main__":
    unittest.main()
