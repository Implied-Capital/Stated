# Check single readings against 300 proxy statements

> Historical experiment. Run the commands below from the [study checkout](https://github.com/Implied-Capital/Stated/tree/15a94049a0426839858fda22450698c5b5f1be6c) to use the original readers. Current runs use [filing search](../../cli.md#read-one-filing) by default.

The question asks for the primary reported multiple of CEO pay to median
employee pay. The [script](benchmark.py) checks the [first sample](cases.csv)
or a [second sample](holdout.csv) of different issuers. It measures exact
answers and whether the supporting passages contain a specific
occurrence of the answer. A byte match cannot establish that a
model interpreted a passage correctly.

For a classification that requires interpreting a grant design across
passages, see the [relative shareholder return study](incentives.md).
The [three-year study](transitions.md) compares two filings in one request
and measures how much it costs to reuse independent readings.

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

For the second sample, append `--holdout` to both Python commands. For
the shorter reading, add `--passages 8` to `run-features`. Prepare a new
database for each run so the second run opens the same number of readings.

## Reference method

From the [filing index](https://data.statedlabs.com/index.parquet) with
SHA-256 `2512451d36ef5248560d794fd728eb1661785ec8a821f22aeb32670d4632f670`,
take the last DEF 14A per CIK accepted in 2026 through November 30 UTC,
breaking ties by SEC URL. Exclude the 18 oil and gas example issuers.
Sort the remaining 1,171 by SHA-256 of their ten-digit CIK and take the
first 150 and the next 150 separately. The filing path follows
`https://www.sec.gov/Archives/edgar/data/`.

Before running Haiku on each sample, an AI coding agent searched the
full filings for patterns and inspected candidate passages and exceptions
to record the primary multiple, including reversed ratios. The references have no
independent human review. Eight are blank in the first sample. Six lack an
identified ratio, one reports two principal executives separately and
one has no employees.
In the second sample eight lack an identified ratio, one defers reporting
to a later filing and one reports two co-CEOs with no primary figure.
The graph and prompt receive no labels or reference offsets. A pending
date always counts separately from a written unknown.

## Observed results

On December 14, 2026 Claude Code 2.1.341 ran Haiku 5.5 with six workers.
We chose eight passages after checking retrieval on the first sample.
Eight retrieved every numeric reference there. A single passage missed 49. We then
tested the same settings on the second sample, running eight first.

| Sample | Passages | Exact numbers | Correct unknowns | Exact with cited range | Input tokens | Seconds | Reported cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| First | 30 | 141/142 | 8/8 | 139 | 3,433,586 | 79.7 | $0.9971 |
| First | 8 | 141/142 | 7/8 | 139 | 1,425,465 | 74.9 | $0.3967 |
| Second | 30 | 140/140 | 10/10 | 139 | 3,447,694 | 77.1 | $1.0037 |
| Second | 8 | 140/140 | 10/10 | 140 | 1,418,795 | 72.4 | $0.3927 |

Each run made 150 calls with no retries. Inputs include uncached tokens,
cache writes and cache reads. Elapsed time excludes database preparation.
Across both samples eight passages cut reported cost by 61%, input
tokens by 59% and elapsed time by 6%. Each setting ran once per sample.

Repeating the second sample with `--passages 8 --workers 12` took 36.5
seconds and reported $0.3903. All 150 answers matched again, with 138
of 140 exact numbers citing the pinned range. No usage limits occurred.
Throughput depends on local resources and account limits.

Gaming & Leisure Properties reported 39 in prose and 39.1 in a table.
Both runs chose 39.1. The reference retained 39. For Alexandria the
shorter reading chose the CEO's 43. The reference and longer reading
recorded an unknown because the proxy gave two executives' ratios.

The citation count requires an exact answer and coverage of the selected
UTF-8 range (`start` inclusive, `end` exclusive). Both runs cited another
occurrence for Wingstop and missed the number for Elastic. The longer
reading cited a passage giving Halliburton's headcount in Kazakhstan,
also 186, without the pay ratio. Test evidence separately for each new field, especially
for interpretations or readings that require several documents.
