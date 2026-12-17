# Preparing and rolling back a release

## Identify the build

Use a clean checkout of the intended commit. Record the commit, Python and linked SQLite versions, platform, release inputs and checksums in the release notes. Set the package version in `pyproject.toml` before building. Use a new version for every published build. During early development use a minor version for a breaking interface or file format and a patch version for compatible fixes. Describe incompatible prototype changes and the steps to recreate the workspace. Update [the changelog](../CHANGELOG.md).

Keep software versions, data versions and database formats separate. Name the compatible base version and catalog in the notes. Exercise both a fresh install and an upgrade with personal data on an isolated test fixture. Stop if an existing published file would become unreadable without a coordinated replacement.

The distribution name is `stated-ai`. Expect `stated_ai` in the wheel and source archive filenames. The older `stated` builds share the same Python module and CLI, so use separate environments to test them. Keep the research database outside the virtual environment.

## Test the exact artifacts

Run both [package checks](../CONTRIBUTING.md#package-checks). For a local candidate, use a new directory outside the checkout. These commands require uv, Node.js, a POSIX shell and a clean Git working tree.

```bash
git rev-parse HEAD
git status --short
node --check stated/ui/static/app.js
work=$(mktemp -d)
uv build --python 3.12 --out-dir "$work/dist"
uv venv --managed-python --python 3.12 "$work/candidate"
uv pip install --python "$work/candidate/bin/python" "$work"/dist/*.whl
(
  cd "$work"
  export HOME="$work" STATED_FETCH=0 STATED_SERVICE=0
  unset STATED_DB STATED_AS_OF STATED_READ_ONLY
  shasum -a 256 dist/* > SHA256SUMS
  candidate/bin/stated doctor
  candidate/bin/stated demo --prepare-only --folder sample
  candidate/bin/stated --db sample/skyworks.sqlite --as-of 2026-07-09 relationships 8eea5931-b8a1-5b0d-9709-8fa56333e45a
  shasum -a 256 -c SHA256SUMS
)
```

Expect two relationships in the bundled example. Verify Apple against the annual disclosure and Qorvo against the agreement and later status excerpt. Check October 27, 2025 separately. Neither example relationship should appear. Repeat the [base update rehearsal](features.md#build-a-base-release) for a data release. Log download sizes, timings, failures, source availability and any untested claims separately from deterministic CI results.

## Before publishing

- Review the proposed tree and reachable history privately for credentials, restricted inputs, research notes, machine-specific paths and large files. Resolve findings before release. Preserve repository history.
- Confirm maintainers can receive a private vulnerability report. Verify contact instructions, issue templates, links, package metadata, dependency notices and data attribution.
- Check that examples reproduce from distributable inputs and that inputs, limitations and service costs are clear. Document any claims that the evidence cannot support.
- Keep the previous wheel, full data files, release manifest and verified backups available. Record their hashes in a trusted location separate from the downloads.
- Obtain explicit publication approval for the package, data and site separately. A merge under `site/` can deploy Pages. The commands above build locally only.

## Publish the Python package

Use PyPI Trusted Publishing for `stated-ai`. The publisher must specify
`Implied-Capital/Stated`, workflow `publish-pypi.yml` and environment `pypi`.
The GitHub environment accepts any tag matching `pypi-v*`, so a new
version needs no change to its settings. For the first
release, configure a [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
under the PyPI account that should own the project.

After publication approval, push a tag named `pypi-v<VERSION>` on the
verified commit. The workflow checks the version and runs the package
checks. A separate job can publish the tested archives using a short-lived
identity. Check the release on PyPI, compare the two SHA-256 hashes with
the build log, then run `pip install stated-ai` and `stated examples transcripts`
in a fresh environment. PyPI's index can serve the previous version for a
minute after the upload, so install `stated-ai==<VERSION>`. Then publish the
GitHub release from the same tag with `gh release create pypi-v<VERSION> --verify-tag`,
using the changelog entry as its notes.

## Roll back

Stop the UI, feature sessions and other writers. Preserve the affected folder for diagnosis. Keep any new work separate until it can be recovered. Restore a known good backup to a **new folder**, including the database and any SQLite sidecars captured with it. Take backups with all writers closed or with SQLite's backup facility.

Verify the previous artifacts against their saved hashes. Reinstall the previous wheel into a fresh environment and use it with the matching restored data. For example, set `previous` to the verified wheel path and `restored` to the restored database path.

```bash
uv venv --managed-python --python 3.12 "$work/rollback"
uv pip install --python "$work/rollback/bin/python" "$previous"
"$work/rollback/bin/stated" --db "$restored" doctor
"$work/rollback/bin/stated" --db "$restored" --read-only layers
```

Install any required extras from the previous release's environment. Verify known values, cited text and personal links before resuming work. A pull only moves forward. Leave a failed rollout paused until the replacement has passed the same tests, and release any correction under a new version.
