# What you can reproduce

Start with [installation](../README.md#installation-and-requirements) and `stated doctor`. A checkout
includes the scripts and tests used below. The installed package includes the
local app, skills, Skyworks demo and [Python examples](examples/README.md). Real trading inputs, agent credentials
and the full document base are separate.

| Part | Available in the checkout | What you supply | Limits |
| --- | --- | --- | --- |
| [Data](base-layer.md) | [Import your documents](python-api.md#bring-your-own-documents), add dated tables or download a catalog | Disk space and a network connection for downloads, your own tables for market data | Coverage varies by filing type and date. A catalog alone has no full filing text. |
| [Search](base-layer.md) | Find dated passages, verify source bytes, run a local service and [measure retrieved table coverage](examples/search/README.md) | Hosted access or local files and the relevant models for local retrieval | The hosted service logs searches. Additional scoring can send passages to configured providers. |
| [Ask](python-api.md#ask-a-question) | Ask a question locally with a read-only harness or replay a checked response | Your signed-in harness for live answers | Checks quoted text and values. Interpretation and model hindsight need scrutiny. |
| [Features](features.md) | Define, schedule, run, derive, review and export. Read the base’s published values and relationships. | Dated sources, a harness for live agent readings, optional PyArrow for Parquet | Current graph contents are filtered by date. Historical edits are not reconstructed. |
| [Factors](factors.md) | Estimate daily exposure returns, inspect controls, shuffled and split samples, save a local trial | A local returns table for the pandas API. Add a calendar, membership and tradability for the full trial. | No vendor feeds. Independent rereading requires additional readings. |
| [Risk](risk-statistics.md) | Forecast one and 21 sessions, inspect pairs and attribution, compare saved models | NumPy, SciPy, pandas and dated market inputs. Optional business mix, earnings, options and deals. | No evidence here of outperformance in actual markets. The model estimates risk only. |

## Start offline

The first three examples work from any folder after installing Stated.
The remaining scripts require a checkout and the dependencies in each guide.
All work offline.

| Replay | What to check |
| --- | --- |
| [Derived features](examples/README.md) (`stated examples`) | Recompute guidance widths from earnings calls and customer, pricing and geographic contributions from SEC filings. |
| [Factor returns](factors.md#try-a-factor-with-real-exposures) (`stated examples factors`) | Five of six issuers have comparable China sales shares. The two invented return moves reverse. |
| Skyworks (`stated demo`) | Open `customer_concentration`, select Skyworks and expand Apple under **Members standing** to verify the 67% share against the filing. |
| [Stop and resume](examples/feature-run/) | Three companies and 27 scheduled dates. The replay leaves five readings and 22 confirmations. A further run requests no work. |
| [Historical panel and Ask](examples/feature-run/advanced.py) | The nine-date panel covers 19 of 23 eligible rows. The April 2025 answer cites 10 hours per employee. Later data changes the value to 12. The graph file stays unchanged. |
| [Factor and risk reports](examples/risk/) | Recover the planted 0.013 coefficient, open a one-day attribution, compare 81 daily and 61 overlapping longer windows and generate three local maps. |

For a live run, review the [feature example](examples/feature-run/) and
[provider and privacy guidance](base-layer.md) first. The offline timings
exclude installation unless stated. A live answer or reading can cost money.

The [CEO pay ratio benchmark](examples/pay-ratio/) checks live single readings against source references prepared before the model runs. It compares two passage limits across 300 companies, reporting exact answers and citation coverage separately. A [second study](examples/pay-ratio/incentives.md) tests three passage limits on 60 executive pay plans, including how often a reading mistakes a new plan for the last completed year’s grants.

## Map coverage

The [base](../stated/base.json) through December 11, 2026 includes these readings.
Counts include unknown values. The data comes from Stated’s [published features](https://statedlabs.com/features/)
and twelve curated readings of filings from seven companies, plus the acquisition filing history.

| Family | Available sample | Verification |
| --- | --- | --- |
| Organic revenue growth | 5,541 readings for 1,041 issuers | P&G's October 22 value of 4% became available at 20:10:33 UTC, after a 20:00 close. |
| Business mix | 6,490 readings for 1,490 issuers and 12,219 member rows | Compare Disney's fiscal 2025 allocation with the published members. Skyworks has a separate inferred classification. |
| Customer concentration | Four readings covering five customers | Apple accounted for 67% of Skyworks’ fiscal 2025 revenue. NVIDIA and Broadcom left three customers unnamed. |
| Acquisition filings | 1,632 readings for 805 filers | 632 observations identify events at 434 filers. Buyer and target can report the same deal. |
| Proposed acquisitions | Eight readings covering four proposals | Microsoft and Chevron closed their deals. Adobe’s deal was terminated. The latest Skyworks reading still describes a proposal. |

The initial [acquisition history](map.md#acquisition-filings) spans April 25, 2018
through November 30, 2026. It uses selected 8-Ks near merger communications
and subsequent reports by targets. Seventeen failed readings were excluded.
Of 1,592 checked readings, 974 found no event. A supplemental keyword search through
December 11 added 39 readings, including five agreement reports and nine
closing reports. With the [form rules](map.md#acquisition-filings) and
filings through December 11, the publisher finalized December 1–10 and
added one reading. A December 7 Form 425 put GameStop's December 8
8-K and earnings release on the reading list. The reader found no new
deal in those documents.
The sample is incomplete. A missing filing cannot establish that a deal
never occurred. For 128 readings, input documents span more than one UTC
date and the reading becomes available on the later day.

The December 10 source files contain 5,592 growth readings and 6,506 business mix readings.
We left out 52 growth and 16 business mix readings across 13 issuers because
of unresolved quotations, cross-issuer citations or missing membership.
Each exclusion covers a whole issuer history for that feature. The
[release manifest](../stated/base.json) lists the omissions and source hashes.
The next daily update added one Kroger growth reading. The
[additional disclosure sample](map.md#additional-disclosure-sample) includes
the filing dates, excerpts and counterparties for six issuers beyond Skyworks.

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
document records. The combined catalog download is about 158 MB. The full base was
about 11 GB compressed and needs about 34 GB unpacked. Plan for additional
space while unpacking. The rehearsal checked the catalog and selected full
documents. It did not install that entire base on the test machine.

Use the [release guide](releasing.md) to repeat the checks on an exact
candidate, including its dependency versions and checksums. Keep the
software, compiled data and original filings under their respective
[terms](../README.md#license-and-foundations).
