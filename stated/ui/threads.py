"""Threads of questions and their checked answers, kept in the app's own file, and the one read-only
session that answers each question. Nothing here writes to the graph."""

from contextlib import contextmanager
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from uuid import uuid4

from ..agents.answers import check_answer
from ..agents.harness import HarnessError
from ..storage.store import RecordStore, _date

_VERSION = 6

# What the user may give a question, in minutes, and what the session is told about it.
EFFORTS = {1: "You have about one minute: a few lookups, then answer.", 5: "You have about five minutes."}
DEFAULT_EFFORT = 5
INTERRUPTED = "The app was stopped before this question was answered."


def time_limit(effort: int) -> float:
    """Seconds after which a session is stopped: twice its effort, and never less than five minutes over."""
    return 60 * max(2 * effort, effort + 5)


def check_turn(question, effort, as_of) -> None:
    """Raise ValueError unless these can be asked: a question, an effort in minutes, and a cutoff date or None."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a nonblank string")
    if effort not in EFFORTS:
        raise ValueError(f"effort must be one of {', '.join(map(str, EFFORTS))} (minutes)")
    if as_of is not None and (not isinstance(as_of, str) or _date(as_of) is None):
        raise ValueError("as_of must be a date, like 2023-02-24, or None")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class ThreadStore:
    """Questions and answers in their own SQLite file beside the workspace; the graph holds the knowledge."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
                db.execute(f"PRAGMA user_version = {_VERSION}")
            elif version != _VERSION:
                raise ValueError(f"Incompatible thread store version {version}; expected {_VERSION}. "
                                 f"Delete {self.path} to start a new one.")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_thread(self, question: str, *, harness: str) -> str:
        """A new thread titled by its first question; ask the question itself with start_turn."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question must be a nonblank string")
        title, thread_id = " ".join(question.split()), str(uuid4())
        with self._db() as db:
            db.execute("INSERT INTO threads (id, title, harness, created_at) VALUES (?, ?, ?, ?)",
                       (thread_id, title if len(title) <= 80 else title[:79] + "…", harness, _now()))
        return thread_id

    def threads(self) -> list[dict]:
        """Every thread, newest first."""
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, title, harness, created_at FROM threads ORDER BY created_at DESC, rowid DESC")]

    def thread(self, thread_id: str) -> dict:
        """A thread with its turns in order; a missing thread raises KeyError."""
        with self._db() as db:
            row = db.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
            if row is None:
                raise KeyError(thread_id)
            turns = db.execute("SELECT * FROM turns WHERE thread_id = ? ORDER BY id", (thread_id,)).fetchall()
        return dict(row) | {"turns": [dict(turn) | {"answer": json.loads(turn["answer"]) if turn["answer"] else None}
                                      for turn in turns]}

    def start_turn(self, thread_id: str, question: str, *, effort: int = DEFAULT_EFFORT, as_of: str | None = None) -> int:
        """Record a question as running and return its turn; run_turn answers it. One at a time per thread."""
        check_turn(question, effort, as_of)
        with self._db() as db:
            if db.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone() is None:
                raise KeyError(thread_id)
            if db.execute("SELECT 1 FROM turns WHERE thread_id = ? AND status = 'running'", (thread_id,)).fetchone():
                raise ValueError("this thread's last question is still being answered")
            return db.execute("""INSERT INTO turns (thread_id, question, as_of, effort, status, started_at)
                                 VALUES (?, ?, ?, ?, 'running', ?)""", (thread_id, question, as_of, effort, _now())).lastrowid

    def finish_turn(self, turn_id: int, *, answer: dict | None = None, error: str | None = None) -> None:
        with self._db() as db:
            db.execute("UPDATE turns SET status = ?, answer = ?, error = ?, finished_at = ? WHERE id = ?",
                       ("failed" if answer is None else "done", None if answer is None else json.dumps(answer),
                        error, _now(), turn_id))

    def fail_interrupted(self) -> int:
        """Mark every turn still running as failed, as when the app starts: its session went with the app."""
        with self._db() as db:
            return db.execute("UPDATE turns SET status = 'failed', error = ?, finished_at = ? WHERE status = 'running'",
                              (INTERRUPTED, _now())).rowcount


def run_turn(store: ThreadStore, turn_id: int, *, db_path: str | Path, harness) -> None:
    """Answer a started turn with one fresh session of the harness and store the result. The session is
    read-only (STATED_READ_ONLY), has no web, and when the question carries a cutoff sees what a feature
    session at that date sees (STATED_AS_OF). Its reply is checked here again, by a store that only reads
    at the same cutoff; a reply that is not an answer document, or does not pass, fails the turn with the
    reasons. It is one session, not a loop: nothing is retried."""
    db_path = Path(db_path).resolve()
    with store._db() as db:
        turn = db.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
        # An answer can reveal later events even when none of its citations survive the new cutoff.
        # IS matches two unrestricted turns (NULL) as well as two copies of the same date.
        earlier = db.execute("SELECT question, answer FROM turns WHERE thread_id = ? AND id < ? "
                             "AND status = 'done' AND as_of IS ? ORDER BY id",
                             (turn["thread_id"], turn_id, turn["as_of"])).fetchall()
    env = {key: value for key, value in os.environ.items() if key != "STATED_AS_OF"} | {
        "STATED_DB": str(db_path), "STATED_READ_ONLY": "1", "STATED_FETCH": "0",
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    if turn["as_of"]:
        env["STATED_AS_OF"] = turn["as_of"]
    try:
        with tempfile.TemporaryDirectory() as folder:  # Where the session may keep its draft; SQLite needs the workspace's.
            reply = harness.run(_prompt(turn, earlier), cwd=folder, env=env, writable=(db_path.parent,),
                                timeout=time_limit(turn["effort"]))
    except HarnessError as error:
        return store.finish_turn(turn_id, error=str(error))
    found = document(reply)
    if found is None:
        return store.finish_turn(turn_id, error="The session's reply was not an answer document.")
    with RecordStore(db_path, as_of=turn["as_of"], read_only=True) as db:
        check = check_answer(db, found)
    store.finish_turn(turn_id, answer=check.answer, error=None if check.ok else
                      "The answer did not pass its check: " + "; ".join(check.problems))


def _prompt(turn, earlier) -> str:
    """The skill is installed in the harness, as the README describes; the prompt names it and sets the terms."""
    cutoff = (f" Answer as of {turn['as_of']}: every command shows only what a reader on that date could have seen."
              if turn["as_of"] else "")
    before = "".join(f"\n\nAsked earlier in this thread: {row['question']}\nAnswered: {answer['title']}\n{answer['body']}"
                     for row in earlier for answer in [json.loads(row["answer"])])
    return ("Use the stated-answer skill: answer the question below from the Stated graph and its documents as an "
            "answer document, checked with `stated check-answer`. The research database is the one STATED_DB names. "
            f"This session only reads: it writes nothing to the graph and does not use the web.{cutoff} "
            f"{EFFORTS[turn['effort']]}{before}\n\nQuestion: {turn['question']}")


def document(text: str) -> dict | None:
    """The JSON object in a session's final message, tolerating a code fence or prose around it."""
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(text[start:end + 1]) if start != -1 else None
    except ValueError:
        return None
    return found if isinstance(found, dict) else None
