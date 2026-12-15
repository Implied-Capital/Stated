# How relative shareholder return enters executive pay

> Historical experiment. Run the commands below from the [study checkout](https://github.com/Implied-Capital/Stated/tree/15a94049a0426839858fda22450698c5b5f1be6c) to use the original readers. Current runs use [filing search](../../cli.md#read-one-filing) by default.

Does a company's relative total shareholder return earn part of an equity
award or adjust what the executive earned on other metrics? A proxy can
mention the same measure in a performance comparison, an old grant's
payout and a future plan. Only the regular annual equity program for the
last completed fiscal year counts.

[The definition](incentives.py) records a category. A return relative to
peers or an index can earn a **component** independently, or act as a
**modifier** on another measure. A separate weight takes precedence.
**Neither** requires evidence of a different design. An unclear or absent
regular program gives an unknown.

## Reproduce

Use a checkout with Stated installed. Preparation downloads and checks
30 filings against the hashes from the [pay ratio study](README.md).
The middle command uses Claude Code and can incur charges.

```bash
work=$(mktemp -d)
study=docs/examples/pay-ratio/incentives.py
python "$study" prepare "$work/trial"
ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0 stated \
  --db "$work/trial/trial.sqlite" run-features relative_tsr_role \
  --subjects-file "$work/trial/subjects.txt" --to 2026-11-30 \
  --form "DEF 14A" --reading single --workers 10 --session-minutes 3 \
  --passages 16 --ask "relative TSR performance shares modifier payout peer group" \
  --ask "2025 long term incentive equity awards PSUs performance metrics weight vesting" \
  --author benchmark/claude-haiku-5-5 > "$work/usage.json" 2> "$work/calls.jsonl"
python "$study" score "$work/trial" > "$work/scores.json"
python "$study" score "$work/trial" --reviewed > "$work/reviewed.json"
```

Use a fresh folder for each passage limit. Append `--holdout` to each
Python command for the second group. Add `--check-period` to each Python
command for the follow-up instructions. Score both reference versions
on the same readings. The scorer refuses a different instruction set.

## Selection and reference answers

In each of the two original samples, keep filings accepted in February
through June 2026 UTC. Take the first 24 in the original order. From
the rest take the first six matching the following expression, ignoring
case and replacing line feeds with spaces.

```text
(?:\bR?TSR\b.{0,70}modifi(?:er|es)|modifi(?:er|es).{0,70}\bR?TSR\b)
```

Those twelve additional filings deliberately test confusing uses of
modifiers. The sample does not estimate how common each design is.

An AI coding agent searched the full filings and inspected passages to
set the [original answers](roles.csv) before running Haiku. They have
no independent human review. The database receives the filing and
instructions only. Each citation is checked against its source bytes.
The scorer also tests whether the citations cover one selected occurrence
of the terms, with UTF-8 start inclusive and end exclusive. A second
description elsewhere in a proxy can be equally good evidence.

Reviewing disagreements led to [two corrections](review.csv). Ralliant's
50% weight belongs to its 2026 plan. Its 2025 discussion describes grants
around the separation from Fortive without specifying a regular design.
Ryan Specialty's grant table shows only one equity grant, to a recent hire.
Both reviewed references are unknown. Keep the original scores when
evaluating how well the procedure worked before inspecting the outputs.

## Observations on December 14, 2026

Claude Code with Haiku 5.5 made one call per issuer per setting without
retries. Times sum two 30-company runs, excluding setup. Inputs include
cache reads and writes. Costs are Claude Code's figures.

| Passages | Original matches | Reviewed matches | Cited¹ | Input tokens | Output tokens | Seconds | Cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 30 | 57/60 | 59/60 | 35/56 | 1,242,730 | 71,811 | 49.6 | $0.3865 |
| 16 | 58/60 | 58/60 | 32/56 | 823,042 | 66,037 | 43.5 | $0.2606 |
| 8 | 56/60 | 58/60 | 28/56 | 559,663 | 65,696 | 41.9 | $0.1809 |
| 16 with follow-up instructions | 58/60 | 60/60 | 33/56 | 831,474 | 91,233 | 58.4 | $0.2749 |

¹ Exact categories citing the selected occurrence, out of the 56 reviewed
nonblank references. For example, the 16-passage run correctly cited
Granite Point's four equally weighted measures in a summary table. The
reference used the prose elsewhere in the filing, so this counted as a miss.

With the original instructions all three budgets matched 11 of the 12
challenge cases. The exception was Versant, whose 2026 program was
still in progress. The readings used FY2026 instead of returning an
unknown. On the 48 base cases, the reviewed matches were 48, 47 and
47 respectively. At 16 passages the model classified Ryan Specialty's
new-hire award. At eight it lacked the description of RLI's option grants.

We tried 16 after seeing the first group's results at 30 and eight.
The follow-up required evidence that a fiscal year labeled with the
publication year had already ended. It also clarified how to treat a
single new hire. This resolved the two 16-passage errors on the same
cases used to revise the instructions. It took 34% longer. These are
single runs. The next comparison uses new issuers.

## Later filings from 33 different issuers

After the follow-up, we selected **every** proxy from the two pay ratio
samples accepted from July through November 2026. None of these issuers
were in the first 60. Before running either definition, an AI coding
agent used the full filings to pin [the answers](late.csv), including
32 fiscal years, without independent human review. The Trade Desk's
special meeting supplied no regular program or fiscal year. Credo
explicitly skipped its fiscal 2026 annual grants.

Repeat the commands above with `--later` on the Python commands. Omit
`--holdout` and the `--reviewed` scoring step. Keep both search questions
unchanged, including the year. We ran the revised instructions first,
then the original at 16, eight and 30 passages. Each run made 33 calls
on ten workers without retries.

| Passages | Matches | Exact with selected range | Input tokens | Output tokens | Seconds | Cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 30 | 33/33 | 16/31 | 696,587 | 41,298 | 30.0 | $0.2156 |
| 16 | 33/33 | 13/31 | 457,136 | 38,490 | 24.4 | $0.1460 |
| 8 | 32/33 | 10/31 | 306,173 | 37,884 | 23.9 | $0.0996 |
| 16 with follow-up instructions | 32/33 | 14/31 | 461,742 | 54,941 | 34.1 | $0.1547 |

The extra period check cost time and failed to improve results on new
issuers. Both misses were abstentions on American Well. We counted the
CEO's 2025 long-term award, following a 2024 award, as a regular grant.
The model questioned whether it qualified given the separate grants to
new hires. The reference remains unchanged.

All four runs identified all 32 fiscal years. The scorer accepts a space
after FY and two or four digits in this sample. It also reports exact
string matches. The 30-passage run used 29 exact labels, the others 30.
Keep the raw labels in view when matching on fiscal period.

The selected byte range measures overlap with a single occurrence.
For example, both the grant table and the footnotes give Jack Henry's
relative return condition. The original 16-passage reading cited the
table with the one-third weight. The reference points to another
description. Inspect the actual cited ranges before treating a miss
as unsupported. A citation can also be genuine while the interpretation
is wrong.
