# Does a change in grant terms survive a multi-year reading?

> Historical experiment. Run the commands below from the [study checkout](https://github.com/Implied-Capital/Stated/tree/15a94049a0426839858fda22450698c5b5f1be6c) to use the original readers. Current runs use [filing search](../../cli.md#read-one-filing) by default.

[The comparison](transitions.py) asks how relative shareholder return affects
executive equity awards. Give **both** roles in order, even when identical.
A weight earns a component, a multiplier or gate is a modifier and a clear
alternative gives neither. A missing or unclear grant makes the pair unknown.

## Sample and scoring

From each group of 30 in the [original study](incentives.md), keep
issuers with one DEF 14A in each of 2024, 2025 and 2026, all by June 30.
Take the first ten eligible issuers in each group. Add the remaining
issuers whose wording signal changes across the three years. Score 2
for the original modifier expression, otherwise 1 for
`relative (total (share|stock)holder return|TSR)|\brTSR\b`, otherwise
0, ignoring case and collapsing whitespace. This adds ten companies.

An AI agent searched the [60 earlier filings](earlier.csv) and selected
answers and UTF-8 byte ranges before running Haiku. We reused the
reviewed 2026 labels. No independent human reviewed these answers.
The 60 comparisons share 30 middle filings. Nine show a role change,
47 show stable roles and four are unknown. This sample deliberately
includes wording changes. Several issuers were already used to develop
the single-filing definition.

We loaded all 90 filings first and ran quarterly from June 30, 2024 to
June 30, 2026. Each method confirmed 180/270 dates without a new filing.
Pair wrote 30 initial unknowns without a call. We score two June comparisons
per company, including pending cases, checking dates, hashes and citation
bytes. Period strings are separate from label accuracy.

## Results with Claude Haiku 5.5

Pair shares the passage limit across two filings. Reuse reads each filing
once with eight or 16 passages. The scorer then compares adjacent saved roles in
Python. The reuse cost includes all three years. Input includes cache
reads and writes. Claude Code reported costs. We repeated reuse at eight
passages after seeing the scores. Other methods ran once per sample.

| Reading | Matches | Changes right | False changes | Calls | Input | Output | Seconds | Cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Pair 16 | 51/60 | 9/9 | 1 | 61 | 924,342 | 176,094 | 97.0 | $0.3366 |
| Pair 30 | 53/60 | 7/9 | 2 | 60 | 1,312,406 | 181,720 | 101.0 | $0.4619 |
| Reuse 16 | 54/60 | 8/9 | 1 | 90 | 1,226,620 | 100,606 | 64.6 | $0.3878 |
| Reuse 8 | 55/60 | 9/9 | 0 | 90 | 847,489 | 103,096 | 65.1 | $0.2750 |
| Reuse 8 again | 55/60 | 9/9 | 1 | 90 | 847,423 | 106,258 | 63.2 | $0.2773 |

Every non-null answer cited both expected filings. Of the exact non-null
answers, 15/49, 19/51, 20/53, 21/51 and 20/51 respectively covered both selected ranges.
A different occurrence may give equally good evidence. For example, the
2026 International Flavors proxy describes the new metrics and later
gives the 40% relative return weight in a table. A genuine citation can
also support a misreading. Penske compares common stock prices with peers.
We required evidence of *total* return to count that as a component.

Travelers shows how one disputed middle year affects two comparisons.
We used grant year. Its 2025 proxy first applies the modifier to 2025
grants but also attributes them to 2024 performance in a supplemental
table. Pair 30 and reuse at 16 followed the latter convention. Removing both
Travelers comparisons gives 49/58, 53/58, 54/58, 53/58 and 53/58.
Graham Holdings grants restricted stock every other year. We counted
the intervening year as unknown. The first three runs missed both cases.

At eight passages the first reuse run abstained on all five misses.
It still misread two individual filings whose neighbors were unknown.
The repeat changed four comparisons and made one false change at Penske.
Reuse matched 85/90 individual labels at 16 and eight, then 86/90 on repeat.
The latest 30 filings alone cost $0.0905 and $0.0925 to read at eight
passages, $0.1303 at 16 and $0.1713 for the smaller pair.

## Full sessions on six companies

We took the first three companies with a change and the first three
with stable roles across all years. On the same 12 comparisons, full
Claude Code sessions and fresh 30-passage pairs returned identical
labels, 10/12 matches. Both disagreements were Travelers. All 12 cited
both filings in each run. Full sessions used 201 turns, 6,286,468 input
and 133,546 output tokens, 154.5 seconds and $0.2489. Pairs used 12 turns,
261,440 input and 38,488 output tokens, 42.6 seconds and $0.0931.
This small comparison does not establish equivalent accuracy elsewhere.

## Reproduce

Use a fresh folder per run with Stated installed and embedding keys unset.
The middle command uses Claude Code and can incur charges.

```bash
work=$(mktemp -d)
study=docs/examples/pay-ratio/transitions.py
python "$study" prepare "$work/trial"
ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0 stated \
  --db "$work/trial/trial.sqlite" run-features relative_tsr_transition \
  --subjects-file "$work/trial/subjects.txt" --to 2026-06-30 \
  --form "DEF 14A" --workers 10 --session-minutes 4 --reading pair \
  --passages 16 --ask "relative TSR performance shares modifier payout peer group" \
  --ask "long term incentive equity awards PSUs performance metrics weight vesting" \
  --author benchmark/claude-haiku-5-5 > "$work/usage.json" 2> "$work/calls.jsonl"
python "$study" score "$work/trial" > "$work/scores.json"
```

Change `--passages` to 30 for the larger pair. For reuse, add `--single`
to both Python commands, run `relative_tsr_role` and use `--reading single`
with `--passages 16` or `--passages 8`.

For the six-company runs, after preparation use
`sed -n '1p;2p;3p;6p;10p;12p' "$work/trial/subjects.txt" > "$work/six.txt"`.
Pass that file to `--subjects-file`, add `--from 2025-06-30` and score with
`--subset`. Run pair with 30 passages. In a fresh trial repeat with
`--reading session` and omit `--passages` and both `--ask` options.
