#!/usr/bin/env bash
set -euo pipefail

output=${2:-}
if [[ -n "$output" ]]; then
    mkdir "$output"
    output=$(cd "$output" && pwd)
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
unset VIRTUAL_ENV PYTHONPATH
uv venv --managed-python --python "${1:-3.12}" "$work/env"
source "$work/env/bin/activate"
uv build --python "$VIRTUAL_ENV/bin/python" --out-dir "$work/dist"
# Test the published inputs. Never let a checkout-only fixture hide an incomplete archive.
python -I - "$work" <<'PYTHON'
from pathlib import Path
import sys
import tarfile

work = Path(sys.argv[1])
archive, = (work / "dist").glob("*.tar.gz")
with tarfile.open(archive) as source:
    members = source.getmembers()
    prefix, = {Path(m.name).parts[0] for m in members}
    files = {str(Path(m.name).relative_to(prefix)) for m in members if m.isfile()}
    expected = {str(path) for path in Path("tests").glob("test_*.py")}
    assert expected and not expected - files, sorted(expected - files)
    assert not any(".sqlite" in f or ".context" in f or f.endswith(".parquet") for f in files)
    source.extractall(work / "source", filter="data")
root = work / "source" / prefix
for entry in ("tests", "docs", "README.md"):
    (root / entry).rename(work / entry)
assert not (work / "stated").exists()
PYTHON
cd "$work"
wheel=(dist/*.whl)

started=$SECONDS
uv pip install "${wheel[0]}"
uv pip check
mkdir home
export HOME="$PWD/home"
unset STATED_DB STATED_AS_OF STATED_READ_ONLY OPENAI_API_KEY OPENROUTER_API_KEY
python -I - <<'PY'
from contextlib import closing
from importlib.metadata import distribution
from pathlib import Path
import sqlite3
import sys
import stated

print(sys.version, sqlite3.sqlite_version, stated.__file__)
assert Path(stated.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
from stated._version import USER_AGENT
package = distribution("stated-ai")
assert package.metadata["Name"] == "stated-ai"
assert any(e.group == "console_scripts" and e.name == "stated" and e.value == "stated.cli:main"
           for e in package.entry_points)
from stated import Feature
assert Feature("sales", "What were sales?", float).name == "sales"
assert USER_AGENT == "Stated/" + package.version
assert package.metadata["License-Expression"] == "MIT"
assert package.metadata["Description-Content-Type"].startswith("text/markdown")
assert any("Implied-Capital/Stated" in value for value in package.metadata.get_all("Project-URL"))
for name in ("LICENSE", "NOTICE"):
    resource = next(item for item in package.files if item.name == name)
    if name == "NOTICE":
        assert "Olivier Ledoit and Michael Wolf" in resource.read_text()
assert sqlite3.sqlite_version_info >= (3, 51, 3)
with closing(sqlite3.connect(":memory:")) as database:
    database.execute("CREATE VIRTUAL TABLE docs USING fts5(text)")
PY

stated --help > /dev/null
STATED_FETCH=0 STATED_SERVICE=0 stated demo --prepare-only --folder demo
STATED_FETCH=0 STATED_SERVICE=0 python -I - <<'PY'
from pathlib import Path
from stated.ui.map import browse
from stated.ui.server import App

path = Path("demo/skyworks.sqlite")
app = App(path)
company = "8eea5931-b8a1-5b0d-9709-8fa56333e45a"
member, = app.feature_series("customer_concentration", company)["members"]
assert member["other"] == "Apple Inc."
assert "67%" in app.record(member["id"])["citations"][0]["quote"]
product, = browse(path, "2026-07-09", identity=company)["excerpts"]
assert "analog and mixed-signal" in product["quote"]
assert not browse(path, "2025-10-27", identity=company)["excerpts"]
print("Verified offline passage. Demo database bytes", path.stat().st_size)
PY
echo "Wheel install to first verified passage in $((SECONDS - started)) seconds"
test "$((SECONDS - started))" -lt 300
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

# Exercise the Python quickstart before any optional dependencies are installed.
python -m unittest discover -s tests -p test_offline.py -v

uv pip install "${wheel[0]}[cli,index,evaluation,published,risk,factors]"
uv pip check
python -I -c 'import faiss, numpy, pypdf, pyarrow.parquet, scipy, tiktoken'
python -I -c 'from stated import factor_fit; from stated.risk import shrinkage, stats'
python -m unittest discover -s tests -v

# A release uploads exactly the two files tested here, without rebuilding them.
if [[ -n "$output" ]]; then
    cp dist/*.whl dist/*.tar.gz "$output/"
fi
