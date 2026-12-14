# Check single readings against 150 proxy statements

The question asks for the primary reported multiple of CEO pay to median
employee pay. The [reference file](cases.csv) and [script](benchmark.py)
measure exact answers and whether the supporting passages contain a
specific occurrence of the answer. A byte match cannot establish that a
model interpreted a passage correctly.

## Reproduce the run

Run from a checkout with Stated installed. Preparation downloads about
50 MB from [Stated's SEC compilation](https://statedlabs.com/data/) and
checks each Markdown hash. The middle command uses your Claude Code
login and can incur charges. Use an empty folder for each comparison.

```bash
work=$(mktemp -d)
bench=docs/examples/pay-ratio/benchmark.py
python "$bench" prepare "$work/trial"
ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0 stated \
  --db "$work/trial/trial.sqlite" run-features ceo_pay_ratio \
  --subjects-file "$work/trial/subjects.txt" --to 2026-11-30 \
  --form "DEF 14A" --workers 6 --reading single --session-minutes 3 \
  --ask "CEO pay ratio median employee annual total compensation" \
  --author benchmark/claude-haiku-5-5 > "$work/usage.json" 2> "$work/readings.jsonl"
python "$bench" score "$work/trial" > "$work/scores.json"
```

## Reference method

From the [filing index](https://data.statedlabs.com/index.parquet) with
SHA-256 `2512451d36ef5248560d794fd728eb1661785ec8a821f22aeb32670d4632f670`,
take the last DEF 14A per CIK accepted in 2026 through November 30 UTC,
breaking ties by SEC URL. Exclude the 18 oil and gas example issuers.
Sort the remaining 1,171 by SHA-256 of their ten-digit CIK and take the
first 150. The filing path follows `https://www.sec.gov/Archives/edgar/data/`.

Before running Haiku, an AI coding agent used pattern searches of full
filings and inspected candidate passages and exceptions to record the
primary multiple, including reversed ratios. The references have no
independent human review. Eight are blank. Six lack an identified ratio,
one reports two principal executives separately and one has no employees.
The graph and prompt receive no labels or reference offsets. A pending
date always counts separately from a written unknown.

## Observed results

On December 14, 2026 Claude Code 2.1.341 with Haiku 5.5 completed 150
calls in 79.7 seconds after setup and reported $0.997. It matched 141
of 142 numbers and all eight unknowns. Gaming & Leisure Properties
reported 39 in prose and 39.1 in a table. The reference retained 39
and the model selected 39.1.

Of the 141 exact numbers, 139 cited the pinned UTF-8 range (`start`
inclusive, `end` exclusive). Wingstop cited another occurrence. Elastic's
citation omitted the number. This sample tests one directly disclosed
field. Subjective classifications and multi-document readings need
separate evaluation.
