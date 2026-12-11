#!/usr/bin/env bash
set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
unset VIRTUAL_ENV PYTHONPATH
uv venv --managed-python --python "${1:-3.12}" "$work/env"
source "$work/env/bin/activate"
uv build --python "$VIRTUAL_ENV/bin/python" --out-dir "$work/dist"
cp -R tests "$work/"
cd "$work"
wheel=(dist/*.whl)

uv pip install --no-deps "${wheel[0]}"
uv pip check
mkdir home
export HOME="$PWD/home"
unset STATED_DB STATED_AS_OF STATED_READ_ONLY OPENAI_API_KEY OPENROUTER_API_KEY
python -I - <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import stated

print(sys.version, sqlite3.sqlite_version, stated.__file__)
assert Path(stated.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert sqlite3.sqlite_version_info >= (3, 51, 3)
with closing(sqlite3.connect(":memory:")) as database:
    database.execute("CREATE VIRTUAL TABLE docs USING fts5(text)")
PY

stated --help > /dev/null
stated --db research.sqlite init
python -I - <<'PY'
from stated.harness import SKILLS
from stated.ui.server import App, STATIC

app = App("research.sqlite")
assert app.status()["layers"]
assert app.store.threads() == []
for asset in ("index.html", "app.js", "app.css"):
    assert (STATIC / asset).read_text(encoding="utf-8").strip(), asset
for skill in ("answer", "feature-design", "model", "research", "state"):
    assert (SKILLS / f"stated-{skill}" / "SKILL.md").read_text(encoding="utf-8").strip(), skill
PY

uv pip install "${wheel[0]}[cli,index,evaluation,published]"
uv pip check
python -I -c 'import faiss, numpy, pypdf, pyarrow.parquet, scipy, tiktoken'
python -m unittest discover -s tests -v
