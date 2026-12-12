# What you can reproduce

Start with [installation](../README.md#install) and `stated doctor`. A checkout
includes the scripts and tests used below. The installed package includes the
local app, skills and Skyworks demo. Real trading inputs, agent credentials
and the full document base are separate.

| Part | Available in the checkout | What you supply | Limits |
| --- | --- | --- | --- |
| [Data](base-layer.md) | Download a catalog, use a local base or import dated tables | Disk space and a network connection for downloads, your own tables for market data | Coverage varies by filing type and date. A catalog alone has no full filing text. |
| [Search](base-layer.md) | Find dated passages, verify source bytes and run a local service | Hosted access or local files and the relevant models for local retrieval | The hosted service logs searches. Additional scoring can send passages to configured providers. |
| [Ask](../README.md#ask-a-question) | Ask a question locally with a read-only harness or replay a checked response | Your signed-in harness for live answers | Checks quoted text and values. Interpretation and model hindsight need scrutiny. |
| [Features](features.md) | Define, schedule, run, derive, review and export. Attach a local map. | Dated sources, a harness for live agent readings, optional PyArrow for Parquet | Current graph contents are filtered by date. Historical edits are not reconstructed. |
| [Factors](factors.md) | Estimate daily exposure returns, inspect controls, shuffled and split samples, save a local trial | NumPy, membership, tradability, calendar, returns and controls or residual returns | No vendor feeds. Independent rereading requires additional readings. |
| [Risk](risk-statistics.md) | Forecast one and 21 sessions, inspect pairs and attribution, compare saved models | NumPy, SciPy, pandas and dated market inputs. Optional business mix, earnings, options and deals. | No evidence here of outperformance in actual markets. The model estimates risk only. |

## Start offline

All four replays run after installation without a model, external account
or network access. Run each script in a fresh directory as shown in its guide.

| Replay | What to check |
| --- | --- |
| [Skyworks](../README.md#check-a-filing-offline) | Open July 9, 2026 and follow Apple back to its evidence. On October 27, 2025 neither example relationship is visible. |
| [Stop and resume](examples/feature-run/) | Three companies and 27 scheduled dates. The replay leaves five readings and 22 confirmations. A further run requests no work. |
| [Historical panel and Ask](examples/feature-run/advanced.py) | The nine-date panel covers 19 of 23 eligible rows. The April 2025 answer cites 10 hours per employee. Later data changes the value to 12. The graph file stays unchanged. |
| [Factor and risk reports](examples/risk/) | Recover the planted 0.013 coefficient, open a one-day attribution, compare 81 daily and 61 overlapping longer windows and generate three local maps. |

For a live run, review the [feature example](examples/feature-run/) and
[provider and privacy guidance](base-layer.md) first. The offline timings
exclude installation unless stated. A live answer or reading can cost money.

## Map coverage

The [local map rehearsal](features.md#build-and-try-a-local-map-release)
combines the following families. The December 10, 2026 release files were
used to count available rows. The counts describe those inputs, with unknown
values included. They do not imply that all issuers have been verified.

| Family | Available sample | Verification |
| --- | --- | --- |
| Organic revenue growth | 5,592 readings for 1,051 issuers | P&G's October 22 value of 4% became available at 20:10:33 UTC, after a 20:00 close. |
| Business mix | 6,506 readings for 1,495 issuers and 12,235 member rows | Compare Disney's fiscal 2025 allocation with the published members. Skyworks has a separate inferred classification. |
| Customer concentration | One bundled Skyworks reading | Apple accounted for 67% of fiscal 2025 revenue, directly and indirectly. |
| Proposed acquisitions | Two bundled observations of one proposal | Qorvo terms include $32.50 cash and 0.960 Skyworks shares, subject to the agreement. The later observation still describes a proposal. |

The rehearsal built a sealed local map with 23 readings across five issuers
and 21 supporting documents. A fresh attachment and three updates produced
the same contents while preserving a personal formula. The full economy-wide
map is not included. See the [additional sample](map.md#additional-disclosure-sample)
for six other issuers, including anonymous customers and resolved deals.

Before using an entire published family, check the inputs against the
matching catalog. In the December growth data, nine passages without source
offsets could not be recovered uniquely and exactly. Cross-issuer filings
and missing membership also require reconciliation. A ticker match is
insufficient. Keep uncertain rows out of analyses and retain the exceptions.
Do not treat a partial import as complete.

## How to interpret the factor and risk examples

The [seeded comparisons](examples/risk/#keep-sector-and-add-one-component)
use the same returns for each alternative. Replacing sector with revenue
shares lost on both horizons. Adding those shares alongside sector reduced
loss on the same simulation. That signal was deliberately included in the
return process. Customer links, proposed acquisitions, announced results,
spillovers and unnamed residual movements are optional experiments.
Each has separate scores. Statistical attribution partitions observed
returns using the preceding forecast. It does not establish causality.

The 31 historical website snapshots are from a separate stored run. Their
inputs are unavailable in a clean checkout. The [local generator](examples/risk/#local-map-files)
reproduces the file format with simulated inputs. Do not combine the two
sets of results or infer a track record from the illustrations.

## Release checks

The package workflow builds a wheel and source archive, installs the wheel
outside the source tree and checks the SQLite connection, bundled resources
and first demo passage. It then installs the optional dependencies and runs
the full fixture suite on macOS and Linux with Python 3.12 and 3.15. In the
December rehearsal the interval from wheel installation to the first
verified passage was about one second on each runner. The example database
was 208,896 bytes. This excludes setting up Python and building the wheel.

The live service checks are separate. A December 10 catalog held 396,604
document records. The catalog download was about 130 MB. The full base was
about 11 GB compressed and needs about 34 GB unpacked. Plan for additional
space while unpacking. The rehearsal checked the catalog and selected full
documents. It did not install that entire base on the test machine.

Use the [release guide](releasing.md) to repeat the checks on an exact
candidate, including its dependency versions and checksums. Keep the
software, compiled data and original filings under their respective
[terms](../README.md#license-and-foundations).
