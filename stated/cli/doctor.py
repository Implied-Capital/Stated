"""Offline installation and workspace diagnostics. Never echo provider settings or exception text."""

from contextlib import closing
from importlib import import_module
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from ..retrieval.embedding import embedder_from_environment
from ..catalog.hosted import service_address
from ..retrieval.reranking import OpenRouterReranker, reranker_off
from ..storage.store import _SCHEMA_VERSION, sqlite_problem


def _writable(path: Path) -> bool:
    folder = path.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        with NamedTemporaryFile(dir=folder):
            return not path.exists() or (path.is_file() and os.access(path, os.W_OK))
    except OSError:
        return False


def _schema(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return True, "New workspace; no database yet"
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as database:
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version != _SCHEMA_VERSION:
                return False, f"Found version {version}, expected {_SCHEMA_VERSION}"
            database.execute("SELECT name, writable FROM layers LIMIT 1")
            database.execute("SELECT id FROM features LIMIT 0")
    except sqlite3.Error:
        return False, "Cannot read the research schema"
    return True, f"Research schema version {version}"


def _resources(root: Path) -> list[str]:
    files = ["schema.sql", "ui/schema.sql", "ui/static/index.html", "ui/static/app.js", "ui/static/app.css"]
    files.extend(f"skills/stated-{name}/SKILL.md" for name in ("answer", "feature-design", "model", "research", "state"))
    missing = []
    for name in files:
        try:
            if (root / name).read_bytes().strip():
                continue
        except OSError:
            pass
        missing.append(name)
    return missing


def diagnose(db_path: Path | None = None) -> dict:
    """Check prerequisites for local use separately from optional capabilities."""
    from ..ui.server import HARNESSES, workspace_path

    checks = []

    def check(name, passed, detail, remedy, *, optional=False):
        checks.append({"name": name, "status": "ok" if passed else "optional" if optional else "blocked",
                       "detail": detail, "remedy": None if passed else remedy})

    check("python", sys.version_info >= (3, 12), sys.version.split()[0], "Install Stated with Python 3.12 or later.")
    try:
        problem = sqlite_problem()
    except sqlite3.Error:
        problem = "SQLite could not be opened."
    check("sqlite", problem is None, sqlite3.sqlite_version,
          f"{problem} Reinstall Stated with a Python from uv, Homebrew or python.org.")
    try:
        with closing(sqlite3.connect(":memory:")) as database:
            database.execute("CREATE VIRTUAL TABLE docs USING fts5(text)")
    except sqlite3.Error:
        check("fts5", False, "Unavailable", "Use a Python whose SQLite includes FTS5.")
    else:
        check("fts5", True, "Available", None)

    missing = _resources(Path(__file__).parents[1])
    check("resources", not missing, "Missing: " + ", ".join(missing) if missing else "Schemas, UI and five skills",
          "Reinstall Stated from a clean checkout or wheel.")
    try:
        path = workspace_path(db_path)
        check("workspace", _writable(path), str(path), "Choose a writable location with --db FILE.")
        compatible, detail = _schema(path)
        check("schema", compatible, detail, "Check --db FILE. Keep the old file and recreate incompatible prototypes.")
    except (OSError, RuntimeError):
        check("workspace", False, "Cannot resolve the workspace", "Choose an accessible path with --db FILE.")

    for name, modules, extra in (("vectors", ("numpy", "faiss"), "index"), ("cli", ("pypdf", "tiktoken"), "cli")):
        try:
            for module in modules:
                import_module(module)
        except (ImportError, OSError, RuntimeError, ValueError):
            check(name, False, f"Cannot load {module}", f"Install the {extra} extra for Stated.", optional=True)
        else:
            check(name, True, ", ".join(modules), None)

    found = [name for name, harness in HARNESSES.items() if shutil.which(harness().executable)]
    check("harness", bool(found), ", ".join(found) if found else "No agent found on PATH",
          "Install and sign in to Claude Code or Codex for Ask and agent sessions.", optional=True)
    try:
        embedder = embedder_from_environment()
    except ValueError:
        check("embeddings", False, "Invalid model", "Unset STATED_EMBEDDING_MODEL to use the default.", optional=True)
    else:
        check("embeddings", embedder is not None, embedder.provider if embedder else "No provider configured",
              "Set OPENAI_API_KEY or OPENROUTER_API_KEY for local embeddings.", optional=True)
    if reranker_off():
        check("scoring", False, "Disabled", "Unset STATED_RERANKER to allow passage scoring.", optional=True)
    elif "STATED_RERANKER_MODEL" in os.environ and os.environ["STATED_RERANKER_MODEL"] not in OpenRouterReranker.MODELS:
        check("scoring", False, "Unknown model", "Unset STATED_RERANKER_MODEL to use the default.", optional=True)
    else:
        configured = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
        check("scoring", configured, "OpenRouter" if configured else "No provider configured",
              "Set OPENROUTER_API_KEY to score document passages.", optional=True)
    try:
        address = service_address()
        if address and not urlsplit(address).hostname:
            raise ValueError
    except ValueError:
        check("catalog", False, "Invalid service address", "Use an HTTP(S) STATED_SERVICE or unset it.", optional=True)
    else:
        check("catalog", bool(address), "Service configured" if address else "Service disabled",
              "Unset STATED_SERVICE for hosted filing reads, or use a full local base.", optional=True)
    return {"ok": not any(item["status"] == "blocked" for item in checks), "checks": checks}


def format_report(report: dict) -> str:
    lines = ["Local checks passed." if report["ok"] else "Local checks found blockers."]
    for item in report["checks"]:
        line = f"[{item['status']}] {item['name']}: {item['detail']}"
        if item["remedy"]:
            line += " — " + item["remedy"]
        lines.append(line)
    return "\n".join(lines)
