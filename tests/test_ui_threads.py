from contextlib import closing
import json
import os
from pathlib import Path
from stated._sqlite import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from stated import RecordStore
from stated.harness import HarnessError
from stated.ui.threads import INTERRUPTED, ThreadStore, document, run_turn, time_limit

QUOTE = "Sales to one direct customer represented 22% of total revenue"


class Harness:
    """Stands in for the user's agent: keeps what each session was given and replies as the test set it to."""

    name = "fake"

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def run(self, prompt, *, cwd, env=None, timeout=None, writable=()):
        self.calls.append({"prompt": prompt, "cwd": Path(cwd), "env": dict(env), "timeout": timeout,
                           "writable": tuple(writable)})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply(self.calls[-1]) if callable(self.reply) else self.reply


class ThreadTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / "research.sqlite"
        with RecordStore(self.path) as loader:
            self.company = loader.create("Entity", text="PowerFrame (fictional)", author_id="a").id
            self.source = loader.ingest_source(description="PowerFrame 10-K", document_text=QUOTE + ".", author_id="a",
                                               attributes={"published": "2024-02-21"}).id
        with RecordStore(self.path, as_of="2024-06-28") as run:
            self.finding = run.create("Finding", text="One customer was 22% of revenue.", author_id="agent").id
        self.store = ThreadStore(self.path.with_name("research.threads.sqlite"))

    def answer(self, record, **source):
        return json.dumps({"title": "One customer was 22% of revenue.", "body": "The filing says so. [1]",
                           "sources": [{"record": record} | source]})

    def ask(self, harness, question="How concentrated are PowerFrame's sales?", thread=None, **options):
        thread = thread or self.store.create_thread(question, harness=harness.name)
        turn = self.store.start_turn(thread, question, **options)
        run_turn(self.store, turn, db_path=self.path, harness=harness)
        return thread, self.store.thread(thread)["turns"][-1]

    def test_a_question_is_answered_by_one_read_only_session(self):
        harness = Harness("Here is the answer.\n```json\n" + self.answer(self.source[:8], quote=QUOTE) + "\n```")
        with mock.patch.dict(os.environ, {"STATED_AS_OF": "2020-01-01"}):  # The app's own cutoff is not the question's.
            thread, turn = self.ask(harness)
        self.assertEqual((turn["status"], turn["error"], turn["as_of"], turn["effort"]), ("done", None, None, 5))
        self.assertEqual(turn["answer"]["sources"], [{"record": self.source, "kind": "Source", "text": "PowerFrame 10-K",
                                                      "quote": QUOTE}])
        (call,) = harness.calls  # One session, not a loop.
        self.assertEqual({key: call["env"].get(key) for key in ("STATED_DB", "STATED_READ_ONLY", "STATED_FETCH", "STATED_AS_OF")},
                         {"STATED_DB": str(self.path), "STATED_READ_ONLY": "1", "STATED_FETCH": "0", "STATED_AS_OF": None})
        self.assertEqual((call["timeout"], call["writable"]), (time_limit(5), (self.path.parent,)))
        self.assertNotEqual(call["cwd"], self.path.parent)
        for part in ("stated-answer skill", "only reads", "Question: How concentrated are PowerFrame's sales?"):
            self.assertIn(part, call["prompt"])
        self.assertNotIn("Answer as of", call["prompt"])
        self.assertEqual([t["id"] for t in self.store.threads()], [thread])

    def test_a_question_as_of_a_date_is_answered_from_what_that_date_saw(self):
        harness = Harness(self.answer(self.finding))  # Written by a run at the June cutoff.
        _, march = self.ask(harness, as_of="2024-03-01", effort=1)
        self.assertEqual((march["status"], march["answer"], march["as_of"]), ("failed", None, "2024-03-01"))
        self.assertRegex(march["error"], r"^The answer did not pass its check: sources\[1\]: no record")
        self.assertEqual((harness.calls[0]["env"]["STATED_AS_OF"], harness.calls[0]["timeout"]), ("2024-03-01", 360))
        self.assertIn("Answer as of 2024-03-01", harness.calls[0]["prompt"])
        _, june = self.ask(harness, as_of="2024-06-28")
        self.assertEqual((june["status"], june["answer"]["sources"][0]["record"]), ("done", self.finding))

    def test_what_the_session_is_given_cannot_write(self):
        tried = {}

        def session(call):  # An agent that tries to write with what it was handed, then reads.
            run = lambda *arguments, payload=None: subprocess.run(
                [sys.executable, "-m", "stated", *arguments], input=json.dumps(payload) if payload else None, text=True,
                capture_output=True, env=call["env"] | {"PYTHONPATH": str(Path(__file__).resolve().parents[1])})
            tried["create"] = run("create", "Entity", "--input", "-", payload={"text": "A lender", "author_id": "agent"})
            tried["dated"] = run("--as-of", "2024-06-28", "create", "Finding", "--input", "-",
                                 payload={"text": "A note.", "author_id": "agent"})
            tried["read"] = run("list", "--kind", "Entity")
            return "I could not write anything."

        _, turn = self.ask(Harness(session))
        self.assertEqual([tried[name].returncode for name in ("create", "dated", "read")], [1, 1, 0])
        self.assertIn("create is not available in a read-only session", json.loads(tried["create"].stderr)["error"])
        self.assertEqual([r["id"] for r in json.loads(tried["read"].stdout)["records"]], [self.company])
        self.assertEqual((turn["status"], turn["error"]), ("failed", "The session's reply was not an answer document."))
        with RecordStore(self.path) as db:
            self.assertEqual(len(db.list_records().records), 3)  # The company, the filing and the run's Finding.

    def test_a_follow_up_is_given_the_thread_so_far(self):
        harness = Harness(self.answer(self.source, quote=QUOTE))
        thread, _ = self.ask(harness)
        harness.reply = "I could not find it."
        _, failed = self.ask(harness, "And the year before?", thread=thread)
        self.assertEqual((failed["status"], failed["error"]), ("failed", "The session's reply was not an answer document."))
        harness.reply = self.answer(self.source, quote=QUOTE)
        self.ask(harness, "Who is the customer?", thread=thread)
        first, _, third = (call["prompt"] for call in harness.calls)
        self.assertNotIn("Asked earlier", first)
        self.assertIn("Asked earlier in this thread: How concentrated are PowerFrame's sales?\n"
                      "Answered: One customer was 22% of revenue.\nThe filing says so. [1]", third)
        self.assertNotIn("And the year before?", third)  # A question that got no answer is not context.
        self.assertTrue(third.endswith("Question: Who is the customer?"))

    def test_follow_ups_only_receive_questions_and_answers_at_the_same_cutoff(self):
        harness = Harness(self.answer(self.source, quote=QUOTE))
        thread, _ = self.ask(harness, "June question", as_of="2024-06-28")
        for day, question in [(None, "Unrestricted question"), ("2024-03-01", "March question")]:
            _, turn = self.ask(harness, question, thread=thread, as_of=day)
            self.assertEqual(turn["status"], "done")
            self.assertNotIn("Asked earlier", harness.calls[-1]["prompt"])
            self.assertNotIn("22%", harness.calls[-1]["prompt"])

        for day, expected in [("2024-06-28", "June question"), (None, "Unrestricted question"),
                              ("2024-03-01", "March question")]:
            self.ask(harness, "What changed?", thread=thread, as_of=day)
            prompt = harness.calls[-1]["prompt"]
            self.assertIn("Asked earlier in this thread: " + expected, prompt)
            self.assertEqual(prompt.count("Answered:"), 1)

    def test_a_session_that_fails_is_stored_with_its_reason(self):
        _, turn = self.ask(Harness(HarnessError("Could not start claude: not found")))
        self.assertEqual((turn["status"], turn["error"], turn["answer"]), ("failed", "Could not start claude: not found", None))
        self.assertIsNotNone(turn["finished_at"])
        thread = self.store.create_thread("Left running?", harness="fake")
        self.store.start_turn(thread, "Left running?")
        self.assertEqual(self.store.fail_interrupted(), 1)
        self.assertEqual([(t["status"], t["error"]) for t in self.store.thread(thread)["turns"]], [("failed", INTERRUPTED)])

    def test_the_store_checks_what_it_is_given(self):
        thread = self.store.create_thread("  A question\n " + "long " * 30, harness="fake")
        self.assertEqual(len(self.store.threads()[0]["title"]), 80)
        for question, options, error, message in (
                (" ", {}, ValueError, "question must be a nonblank string"),
                ("Why?", {"effort": 20}, ValueError, "effort must be one of 1, 5"),
                ("Why?", {"as_of": "June 2024"}, ValueError, "as_of must be a date"),
                ("Why?", {"as_of": 20240628}, ValueError, "as_of must be a date")):
            with self.subTest(options=options), self.assertRaisesRegex(error, message):
                self.store.start_turn(thread, question, **options)
        with self.assertRaises(KeyError):
            self.store.start_turn("missing", "Why?")
        with self.assertRaises(KeyError):
            self.store.thread("missing")
        with self.assertRaisesRegex(ValueError, "question must be a nonblank string"):
            self.store.create_thread("", harness="fake")
        self.store.start_turn(thread, "Why?")
        with self.assertRaisesRegex(ValueError, "still being answered"):
            self.store.start_turn(thread, "And then?")
        with closing(sqlite3.connect(self.store.path)) as sql, sql:
            sql.execute("PRAGMA user_version = 5")
        with self.assertRaisesRegex(ValueError, "Incompatible thread store version 5; expected 6"):
            ThreadStore(self.store.path)

    def test_the_document_is_found_in_a_reply(self):
        self.assertEqual(document('Done.\n```json\n{"title": "T", "body": "B"}\n```\n'), {"title": "T", "body": "B"})
        for reply in ("No.", "{not json}", "[1, 2]", ""):
            self.assertIsNone(document(reply))


if __name__ == "__main__":
    unittest.main()
