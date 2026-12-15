# Customer inventory drag in 500 companies over five years

Did the latest quarterly or annual filing say customers were drawing
down inventory and hurting the issuer's sales, shipments, volume, orders
or demand? The [definition and screen](panel.py) are fixed across issuers.
A supply constraint, a risk warning or lower inventory on the issuer's
own books alone cannot establish this effect.

The [five-question benchmark](experiment.md) uses the same reports
to measure the cost and evidence coverage of screens and definitions
that Haiku generated from plain-language questions. The [search comparison](retrieval.md)
keeps those definitions fixed and changes how the reader gets evidence.

## Sample

Use Stated's SEC Markdown compilation and index from the
[base data](https://statedlabs.com/data/) (CC BY 4.0). The trial used
index SHA-256 `2512451d36ef5248560d794fd728eb1661785ec8a821f22aeb32670d4632f670`.
The script checks a digest of the selected rows so subsequent additions
outside the study period need not invalidate the sample.

Order the 1,287 companies with a 10-K accepted in 2020 by SHA-256 of
their ten-digit CIK. Take the first 500. Use their 2020 names. This
historical sample inherits the base's selection of companies that have
been in the Russell 1000. It is not a point-in-time index membership list.

Keep 20 UTC calendar quarters per issuer from 2021 through 2025, even
after a company stops filing. Of 8,966 reports, use the newest 10-K
or 10-Q accepted each quarter, breaking ties by SEC URL. A later filing
in the quarter can supersede an earlier disclosure. Use the signal only
after the cutoff day. The period end may be much earlier.

## Reproduce

Use the [study checkout](https://github.com/Implied-Capital/Stated/tree/15a94049a0426839858fda22450698c5b5f1be6c) to reproduce the original prompt. Current runs use the shorter Haiku prompt even with supplied passages.

Install Stated with the `published` extra. Preparation downloads about
2.4 billion characters of text. Use a new folder. The two run commands
invoke Claude Code with Haiku 5.5 and can incur charges. Resume interrupted
readings with the same command. Each trial has separate usage and call logs.

```bash
work=$(mktemp -d)
study=docs/examples/inventory/panel.py
curl -fL https://data.statedlabs.com/index.parquet -o "$work/index.parquet"
python "$study" prepare "$work" --index "$work/index.parquet"
python "$study" run "$work"
python "$study" export "$work"
python "$study" run "$work" --repeat
python "$study" export "$work" --repeat
python docs/examples/inventory/score.py "$work"
```

Compare `main/panel.csv` and `repeat/panel.csv` by CIK and cutoff.
The repeat uses the first 50 companies in a separate database.
The screen finds explicit destocking language or an inventory term
near a buyer and a change word. It merges nearby windows and supplies
up to 30 passages in filing order. Only selected filings enter the
reading databases. The CSV combines the full screen with these readings.
Citations identify half-open UTF-8 byte ranges in the original Markdown
at `https://data.statedlabs.com/edgar/data/{filing}.md`.

| Status | Indicator | Meaning |
| --- | --- | --- |
| headwind | 1 | Reported downstream inventory drag |
| other | 0 | Model identified a different meaning |
| no_match | 0 | Screen found no candidate in the report |
| uncertain | blank | Model could not resolve the evidence |
| no_report | blank | No report of either form in this quarter |
| pending or unavailable | blank | Incomplete reading or retrieval |

Zero means no qualifying disclosure found. It cannot establish the
absence of economic pressure. No value carries across quarters.

## Measured run

On December 14, 2026, one definition ran without issuer-specific edits.
The main feature ID was `b9d5f1e0-060b-4b48-bd12-d57830e915b0`.
Stated retrieved all 8,919 selected reports across 484 issuers. Of these,
1,127 reports from 159 issuers reached Haiku.

| Form | Reports | No match | Headwind | Other | Uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10-K | 2,233 | 1,772 | 95 | 213 | 153 |
| 10-Q | 6,686 | 6,020 | 239 | 234 | 193 |
| Total | 8,919 | 7,792 | 334 | 447 | 346 |

The indicator was present for 8,573/10,000 dates. The 1,081 quarters
without a filing stayed blank. Only 781/1,127 readings had a definite
model answer. All 781 cited original filing bytes checked at export.
The 334 positives came from 72 issuers. They count disclosures, so
several may describe the same event. We did no returns test.

Claude Code reported **$2.019** for 1,131 calls including four retries,
6,398,408 input tokens including cache writes and reads, and 826,940
output tokens. That is $0.24 per thousand populated indicators, or
$2.58 per thousand definite model answers counting all calls. The
difference depends on how many reports the screen skips. These estimates
exclude development, review, downloads and local compute.

With the index on disk, fetching and screening took about 280 seconds,
building both databases took 3.6, reading with 16 workers took 354
and exporting took 3.6. Allow about 11 minutes for that run. The trial
overlapped 12 download threads and four screening processes. The example
uses one thread pool and reproduced the same hashes and byte ranges
from cached documents. Its duration can differ.

## Audit

Before inspecting model answers, an AI agent searched the full filings
with broader terms and reviewed passages. No human adjudicated the
[references](audit.csv). Within each group take the lowest SHA-256
digests of the filing paths. The audit covers 80 candidates, 40 of
3,427 near misses (related terms or looser proximity) and 40 of 4,365
remaining reports. The scorer checks both exports against the frozen
inputs. Rows below are the original candidate judgments.

| Reference | Model headwind | Model other | Model uncertain |
| --- | ---: | ---: | ---: |
| Headwind | 18 | 2 | 1 |
| Other | 0 | 29 | 23 |
| Uncertain | 4 | 0 | 3 |

Of 22 positive calls, 18 matched and four had ambiguous references.
In 12 of those 18 matches a citation contained the whole reference
range. Another passage can support the same answer. For example,
Caterpillar described dealer inventory changes for both the quarter
and the six months. Matching bytes alone cannot validate the reasoning.

Two omitted passages matter. Hasbro discussed reducing retail inventories
in operating results, while the selected language described a risk.
Newell Brands tied retailer order cuts to inventory rebalancing outside
the selected passage. One reference itself was wrong. The FY2025 filing
for CIK 0000820318 described FY2024 versus FY2023 in the marked passage.
Haiku correctly excluded that prior period. Keeping the original labels
gives 18/21 reference positives found among candidates, or 18/20 with
that correction.

Among skipped reports, two near misses were ambiguous. One background
report from Norfolk Southern linked weaker rock salt demand to high
inventories. The owner was implicit, so treat this as a possible miss.
For the other 77, `not_found` means the broader search found no qualifying
passage. This small stratified review cannot establish population recall.

## Independent repeat

The fresh 50-company run cost $0.249 for 128 calls in 107 seconds.
**116/128** model decisions agreed, including 58 of the 60 original
positives. Ten changed between other and uncertain. One positive became
other and one became uncertain. The 872 dates without a model call are
excluded from agreement. Both runs finished with no pending dates or
reported usage limits.

## Try a different question

The inventory trial above used a hand-written screen. To test whether
Haiku 5.5 can design a screen itself, give Claude Code only a question,
the bundled feature design skill and the output format. This uses your
own login and can incur charges.

```bash
python docs/examples/inventory/design.py design.json \
  "Does management report customers postponing orders due to economic uncertainty?"
```

The example saves the reading instructions, search terms and metered
attempts. A malformed response gets one correction. Each rule centers
on a word or phrase in its first group and requires a term from each
other group within 160 characters on either side. Any rule suffices.
A final `*` accepts further letters. A space also matches a hyphen.
The example interprets these as data and accepts no executable expressions.

Inspect the instructions against your question before using them.
A valid format cannot guarantee that the screen finds enough evidence.
For a blind benchmark keep the first valid design and document errors
without tuning on the test filings.

### Run a generated design

The five examples keep the first valid design for [customer destocking](destocking.json),
[purchasing delays](delays.json), [pricing](pricing.json), [wage pressure](labor.json)
and [weaker demand](demand.json). The pricing question measures whether
management attributed a revenue benefit to higher selling prices.
It makes no judgment about the company's ability to sustain those prices.

Start with the sample created by `panel.py prepare` above. Use one
output directory per design. The screen uses no model calls. Review
the candidate count before starting `read`, which invokes Claude Code
with Haiku 5.5 once per candidate plus any retries. A broad question can
select nearly all the reports. Allow several GB for the sample and each
additional reading database.

```bash
example=docs/examples/inventory
python "$example/trial.py" screen "$work" "$work/labor" "$example/labor.json" --key reported_labor
python "$example/trial.py" read "$work" "$work/labor" --workers 16
```

Use your own `design.json` in place of `labor.json` for another question.
Each screen checks the frozen filing hashes, replaces the inventory
matches, merges windows as above and keeps the first eight in filing
order. The design and selected ranges stay together in `inputs.json`.
Only the definition and original passages go to the reader.

The export in `$work/labor/panel.csv` uses `yes` for a positive disclosure.
It retains the other statuses and missing values described above.
The trial keeps each issuer's dates together, starting with the issuers
with the most matches. Use `--parts 2` or `--parts 4` to divide the
500 companies evenly across smaller databases. Resume an interrupted
reading with the same command. Keep all per-part `summary.jsonl` files
to include earlier attempts in usage totals.

### Calibrate before a full run

See the [held-out results](calibration.md) for the paired comparison,
including estimated and measured costs.

Try a single revision using the first 50 companies in the hash-ordered
sample. Keep all dates of the other 450 companies out of design. This
command invokes Haiku 5.5 on up to 32 matching reports before revision
and up to 32 after, plus two design requests and possible retries.
It uses the same reporting rules as the generated trial.

```bash
python "$example/calibrate.py" "$work" "$example/labor.json" "$work/pilot" --key reported_labor
```

A separate design request sees only the question and common guidance.
It proposes broader search terms. From the pilot reports, rank passages
whose midpoints fall outside the original windows, favoring descriptions
of actual operating results. Give the revision request up to 24 of
these snippets, one per company, together with the original plan, match
rate, sampled answers and excerpts. It sees no reference labels. Keep
the first valid revision. At the same eight-window limit, give management
discussion priority before returning the chosen passages to filing order.

Inspect `pilot.json` for costs, selection and abstention counts. The
10,000-date estimate multiplies the observed reading cost per match
by ten times the matches on the 1,000 pilot dates. It excludes
calibration and is unknown with no matches or missing cost data.
Use `revised.json` as the recipe for `trial.py screen` in a fresh
output folder. Check coverage on separate companies before relying
on a change. The pilot is a research exercise. Its later filings can
influence the design even when testing on different companies.

### Blind review

Keep the earlier [160 inventory judgments](audit.csv) and the
[288 additional cases](review.csv) separate. The same questions and
cutoff rules apply to all issuers. The five designers saw no issuer
data or prior labels. The inventory sample was originally selected
using the hand-written screen, which favors that baseline in a comparison.
Preserve the original FY2025 label for CIK 0000820318 in the file.
For the corrected comparison count it as a prior-period disclosure.

For each other topic, an AI reviewer searched the full text independently
of the generated rules. A separate search ranked short passages using
topic words and signs of actual results, such as causal language, sales
bridges and figures. It penalized possible risks and forecasts. Use the
highest scoring filing per issuer and take the top 40 issuers. Break
ties by ascending SHA-256 of `topic/enriched/filing`, where `filing` is
the relative path in the CSV. These 40 cases include false leads.

From the remaining filings take the 16 lowest SHA-256 digests of
`topic/hit/filing` among generated candidates and the corresponding 16
using `topic/skip/filing` among skips. These samples may repeat issuers.
The reviewer inspected passages and made additional searches when needed,
recording judgments before looking at the model's classifications.
No human adjudicated the references.

- `yes` identifies an actual current disclosure. A positive effect in
  one business suffices for pricing even if total revenue declined.
- `other` identifies a clear different meaning or exclusion, including
  a purely hypothetical example. A reader can abstain on these cases.
- `unsure` marks ambiguous evidence, including unclear timing.
- `not_found` means the review found no useful evidence. It supplies
  no verified negative.

Each nonempty locator marks a short reference passage in half-open
UTF-8 bytes of the identified Markdown. It may need surrounding context.
Another occurrence can support the answer. Review was selective even
within a document and can miss qualifying evidence elsewhere. Use the
fixed cases to test coverage and decisions on these filings. The
strata have different selection probabilities and this sample cannot
establish recall or accuracy in the full population.
