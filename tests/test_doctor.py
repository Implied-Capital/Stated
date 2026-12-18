from contextlib import chdir, closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.cli import main
from stated.doctor import diagnose, format_report


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "research #1.sqlite"
        self.enterContext(patch.dict(os.environ, {"PATH": ""}, clear=True))
        self.enterContext(patch("stated.doctor.import_module", side_effect=ImportError))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("unexpected network request")))

    def report(self, expected=0):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.path), "doctor", "--json"]), expected)
        result = json.loads(output.getvalue())
        self.assertEqual(result["ok"], expected == 0)
        for item in result["checks"]:
            if item["status"] != "ok":
                self.assertTrue(item["remedy"])
        return {item["name"]: item for item in result["checks"]}

    def test_first_run_without_models_or_extras_needs_no_download_or_database(self):
        self.path = self.folder / "new" / "research.sqlite"
        checks = self.report()
        for name in ("python", "sqlite", "fts5", "resources", "workspace", "schema"):
            self.assertEqual(checks[name]["status"], "ok")
        for name in ("vectors", "cli", "harness", "embeddings", "scoring"):
            self.assertEqual(checks[name]["status"], "optional")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_same_workspace_selection_as_ui_and_human_readable_output(self):
        output = io.StringIO()
        with patch("stated.ui.server.DEFAULT_WORKSPACE", self.folder), chdir(self.folder), redirect_stdout(output):
            self.assertEqual(main(["doctor"]), 0)
            with RecordStore(self.path):
                pass
            os.environ["STATED_DB"] = str(self.path)
            self.assertEqual(main(["doctor"]), 0)
        self.assertIn(str(self.folder.resolve() / "research.sqlite"), output.getvalue())
        self.assertIn("[optional] harness:", output.getvalue())
        self.assertIn(str(self.path.resolve()), output.getvalue())

    def test_existing_database_is_not_modified_or_replaced(self):
        with RecordStore(self.path) as store:
            store.create("Entity", text="Example", author_id="test")
        before = self.path.read_bytes()
        self.assertIn("version", self.report()["schema"]["detail"])
        self.assertEqual(self.path.read_bytes(), before)
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("PRAGMA user_version=12345")
        before = self.path.read_bytes()
        self.assertIn("12345", self.report(1)["schema"]["detail"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_broken_database_and_unwritable_workspace(self):
        self.path.write_bytes(b"not a database" * 40)
        with patch("stated.doctor.NamedTemporaryFile", side_effect=PermissionError):
            checks = self.report(1)
        self.assertEqual(checks["workspace"]["status"], "blocked")
        self.assertEqual(checks["schema"]["status"], "blocked")

    def test_old_sqlite_missing_fts_and_incomplete_install(self):
        with patch("sqlite3.sqlite_version_info", (3, 44, 2)), patch("sqlite3.connect", side_effect=sqlite3.Error), \
                patch("stated.doctor.__file__", str(self.folder / "cli" / "doctor.py")):
            checks = self.report(1)
        for name in ("sqlite", "fts5", "resources"):
            self.assertEqual(checks[name]["status"], "blocked")
        for name in ("schema.sql", "ui/static/app.js", "skills/stated-model/SKILL.md"):
            self.assertIn(name, checks["resources"]["detail"])

    def test_the_sqlite_built_into_macos_is_refused_by_name(self):
        from stated import RecordStore

        class Apple:
            def execute(self, sql):
                return self

            def fetchone(self):
                return ("2025-11-04 19:38:17 5af0c8c68c84cdfb18ba5114dcaapl",)

            def close(self):
                pass

        with patch("sqlite3.connect", return_value=Apple()):
            self.assertEqual(self.report(1)["sqlite"]["status"], "blocked")
            with self.assertRaisesRegex(RuntimeError, "built into macOS.*uv, Homebrew or python.org"):
                RecordStore(":memory:")

    def test_provider_selection_without_credentials_in_either_output(self):
        os.environ.update(OPENAI_API_KEY="private-key", OPENROUTER_API_KEY="private-key",
                          STATED_SERVICE="https://private-key@example.com", STATED_RERANKER_MODEL="private-key")
        with patch("stated.doctor.shutil.which", side_effect=lambda name: name == "codex"):
            checks = self.report()
        self.assertEqual(checks["harness"]["detail"], "codex")
        self.assertEqual(checks["embeddings"]["detail"], "OpenAI")
        self.assertEqual(checks["scoring"]["status"], "optional")
        self.assertNotIn("private-key", str(checks))
        self.assertNotIn("private-key", format_report(diagnose(self.path)))
        del os.environ["OPENAI_API_KEY"], os.environ["STATED_RERANKER_MODEL"]
        os.environ["STATED_SERVICE"] = "invalid"
        checks = self.report()
        self.assertEqual(checks["catalog"]["status"], "optional")
        self.assertEqual(checks["embeddings"]["detail"], "OpenRouter")
        self.assertEqual(checks["scoring"]["status"], "ok")

    def test_read_only_session_cannot_probe_workspace_writes(self):
        with redirect_stderr(io.StringIO()), patch("stated.doctor.NamedTemporaryFile") as probe:
            self.assertEqual(main(["--read-only", "doctor"]), 1)
        probe.assert_not_called()
