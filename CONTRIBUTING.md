# Contributing to Stated

Start with the [README](README.md) and [project conventions](AGENTS.md). For a bug, include a minimal synthetic example, the cutoff if relevant, and expected and actual behavior. For security issues, follow [Security](SECURITY.md).

## Develop locally

Use Python 3.12 or later with SQLite 3.51.3 or later and FTS5. The app uses plain JavaScript. From the repository root with uv and Node.js installed, run these commands.

```bash
uv venv --managed-python --python 3.12 .venv
source .venv/bin/activate
uv pip install -e '.[cli,index,evaluation,published,factors,risk]'
stated doctor
python -m unittest discover -s tests -v
node --check stated/ui/static/app.js
git diff --check
```

Use `stated demo` to inspect the local app without signing into an agent or downloading a catalog. With Chrome and the optional Python package `playwright` installed, run `python tools/check-ui.py` to test browser navigation against a temporary demo. Use temporary databases and isolated home directories in tests. Use local HTTP fixtures for network behavior. Keep real credentials, personal workspaces, downloaded documents, financial data and generated indexes out of patches.

## Test the core install

From a clean checkout in a fresh virtual environment with pip, build the package and its dependencies into a temporary directory. Keep pip off public PyPI during installation because the name belongs to another project.

```bash
wheels=$(mktemp -d)
pip wheel --wheel-dir "$wheels" .
(
  cd "$wheels"
  export PIP_NO_INDEX=1 PIP_FIND_LINKS="$wheels"
  pip install stated
  pip check
  stated examples transcripts
)
```

## Package checks

Run both supported CI versions from the repository root.

```bash
bash tools/check-package.sh 3.12
bash tools/check-package.sh 3.15
```

Each check builds a wheel and source archive, installs the wheel in a temporary environment outside the checkout, then runs the tests and offline examples. The build needs package downloads. The tests need no credentials, catalog or research folder.

## Send a change

Branch from current main. Open a focused draft pull request explaining the user-visible behavior, tests, any data-format implications and remaining limitations. Include a failing case for a regression. A change involving dates should exercise both sides of the cutoff. Preserve stable identities, source locators, author information and distinctions between missing and zero.

Keep database definitions together in `stated/schema.sql`. An incompatible prototype should give a clear rebuild error. Explain compatibility with published files and test a clean installation. Run the [wheel checks](#package-checks) when changing packaging or dependencies.

The local UI reads the graph. Agent sessions describe what the evidence supports. Keep forecasts in explicit statistical code. Avoid introducing a hosted dependency, orchestration service or vendor connector.

Changes under `site/` trigger a separate Pages deployment on main. Isolate those changes from software and dataset work. See the [release checklist](docs/releasing.md) before preparing a release.
