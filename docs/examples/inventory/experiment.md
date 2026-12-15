# Can Haiku design a filing feature from one question?

Designing all five features cost about three cents. Claude Code
reported $49.12 for design and reading combined, including $25.82
for readings that ended in abstentions. Three features cost less
than $10 each for 10,000 company-quarters. None reached the target
for finding evidence. Of 126 marked disclosures, the reader saw 73
in full. A small trial on separate companies could catch weak designs
before committing to the full run.

For five [plain-language questions](README.md#run-a-generated-design),
Claude Code generated both the category instructions and literal search
terms with `claude-haiku-5-5`. Each design request ran in a fresh
directory with tools off. No sample filings, reference labels or
hand-written inventory rules went to the designer. Four designs passed
the format check immediately. The demand design needed one repair
because a group exceeded 20 terms. We returned the validation error
to the designer, a step the example now automates. No one edited the
generated plans or made exceptions for individual issuers.

We kept the first valid response, including its interpretation of the
question. For example, the delay design accepted economic conditions as
well as uncertainty. The independent review included current delays
attributed to economic pressures. Pricing measures a disclosed benefit
from higher selling prices. A combined price and mix benefit alone was
ambiguous. Neither feature estimates a company's future behavior.

## Design and execution

The [sample](README.md#sample) contains 500 companies, five years of
quarterly cutoffs, 8,919 filings and 1,081 dates without a filing.
Each feature used the same local cache. Only selected reports went to
the model. Each request received up to eight passages of one filing
and no tools. We checked that each definite answer cited at least
one of the supplied passages. This check verifies the location
of the evidence. It cannot establish that the text supports the
answer. Nothing carried over to the following quarter.

| Question | Design s | Input | Output | Design USD | Screen s | Total time | Total USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Destocking | 39.4 | 11,577 | 9,288 | $0.0068 | 13.4 | 6m 22s | $2.15 |
| Delays | 17.1 | 11,569 | 3,752 | $0.0040 | 12.4 | 15m 50s | $9.17 |
| Pricing | 28.5 | 11,589 | 6,231 | $0.0053 | 17.3 | 24m 30s | $16.30 |
| Labor | 18.6 | 11,583 | 4,123 | $0.0042 | 7.6 | 5m 53s | $2.95 |
| Demand | 27.4 | 20,025 | 6,004 | $0.0073 | 13.2 | 30m 56s | $18.56 |

Design token counts include cache writes, reads and model output.
Design seconds sum actual model calls. Total time adds elapsed design
time (including the interval before repair), screening, database setup,
Stated runs and export. It sums measured stages, excluding queue time
between features, sample acquisition, implementation and audit. The
trial used six screening processes and read with 18 workers for
destocking and 26 for the rest. Destocking and labor each used two
temporary databases. The other three questions used four each.
We removed temporary databases after checking each export.
The example keeps them for further inspection.

| Question | Sent | Yes | Other | Unsure | Calls | Input | Output | USD / 1k definite |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Destocking | 1,219 | 299 | 100 | 820 | 1,227 | 6,984,081 | 804,439 | $5.38 |
| Delays | 4,981 | 177 | 221 | 4,583 | 4,999 | 29,765,592 | 3,345,606 | $23.04 |
| Pricing | 7,499 | 2,586 | 1,023 | 3,890 | 7,518 | 53,403,000 | 5,029,517 | $4.52 |
| Labor | 1,735 | 572 | 51 | 1,112 | 1,744 | 9,724,101 | 1,092,978 | $4.73 |
| Demand | 7,943 | 3,332 | 1,618 | 2,993 | 7,952 | 57,654,610 | 7,226,608 | $3.75 |

The reader gave 9,979 definite answers and abstained on 13,398 of
23,377 requests. The five runs took about 84 minutes combined.
USD amounts are Claude Code estimates including retries. Per-thousand
cost uses all model spending divided by the number of definite model
answers, multiplied by 1,000. A screen skip produces a zero disclosure
indicator even when the evidence was missed. An abstention produces
a blank. Neither can establish absence of the underlying condition.

## Review

The [blind reference cases](README.md#blind-review) include 160 from
the original trial and 72 per additional question. These are AI
judgments on a sample enriched for likely disclosures. The results
do not estimate population accuracy or recall. The first four metrics
share the same denominator of positive references. Count a passage
as found if the reader received the whole marked range. Other passages
can support a positive answer. Count agreement on all clear references
that reached the model, including alternatives. Abstentions count
against agreement. This jointly tests passage choice and classification.

| Question | Filing selected | Passage found | Flagged | Reference cited | Agreed | Abstained |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Destocking | 17/21 | 10/21 | 15/21 | 8/21 | 19/40 | 21/40 |
| Delays | 9/10 | 7/10 | 7/10 | 7/10 | 11/42 | 30/42 |
| Pricing | 34/36 | 24/36 | 26/36 | 16/36 | 31/48 | 17/48 |
| Labor | 12/24 | 7/24 | 8/24 | 6/24 | 9/23 | 14/23 |
| Demand | 35/35 | 25/35 | 34/35 | 19/35 | 42/52 | 7/52 |

Across the five questions the model abstained on 89 of 205 clear
cases it received. Its 116 definite answers agreed with the reference
in 112 cases. All four disagreements were positive readings on
filings marked `other` (one delay and three demand cases). The reader
sometimes used evidence outside the marked passage. For example, the
Salesforce reviewer marked a hypothetical acquisition risk, while the
reader found pandemic-related purchase delays with unclear timing.
The scorer reports the counts separately for each sample group,
reference label and reading in `comparisons`.

The comparison corrects the documented prior-year reference error.
On the original inventory labels, the generated plan selected 18/22
positive reports and identified 15. The hand-written plan selected
21/22 and identified 18. The inventory audit oversamples filings
selected by that hand-written plan. The new experiment also changed
the reading instructions and limited the passages. It cannot isolate
the effect of generating the screen automatically.

## What limited the results?

The screen skipped 19 of the 126 positive filings. In another 14
the matching windows missed the marked passage entirely. In 20 more
the passage was available after the eighth window. Removing the
limit would raise coverage from 73/126 to 93/126. Selecting windows
whose midpoint falls under a management discussion heading first
would cover 85/126 at the original limit. Neither comparison changes
the measured decisions.

- The delay design broadened the question and matched accounting phrases
  such as deferred revenue near customers. It spent $8.36 on calls that
  ended in abstentions, 91% of the reading cost.
- The labor design skipped half of the positive reference filings.
  One discussed merit increases, another annual base salaries. More
  room for passages within the selected filings would still leave
  those reports out.
- The first eight matches can fill the entire budget before the
  discussion of operating results. As a diagnostic after the run,
  we prioritized management discussion (Item 7 in a 10-K and Item 2
  in a 10-Q), keeping filing order within each group. At the same
  eight-window limit the marked coverage rose from
  24/36 to 30/36 for pricing and from 25/35 to 31/35 for demand.
  Even four such passages covered 25/36 and 24/35 respectively.
  The eight-window change did not improve the other three topics.
  This exploratory comparison reuses reviewed cases. It tests passage
  containment only. No model saw the reordered passages.

The proposed targets were under ten minutes for design, under $10
for each panel, over 95% reference passage coverage, over 90% agreement
on clear candidates and no per-company intervention. All designs met
the time target. None met the passage or agreement targets. They need
evaluation against independently located passages before relying on
their signals. This experiment did not test predictive value.

## Reproduce

Follow the [sample preparation and reading instructions](README.md).
Use the five supplied JSON files to reproduce the frozen screens.
The scorer verifies the sample and passage digest, definition, row
order, statuses, original source hashes and citation ranges. Rerunning
the model can change answers and costs. Each reading log counts only
execution. Design usage lives in the output of `design.py`.

For example, after preparing the sample and setting `work` to its
directory, run the following for labor. Choose a fresh output folder.

```bash
example=docs/examples/inventory
out="$work/labor-reproduction"
python "$example/trial.py" screen "$work" "$out" "$example/labor.json" --key reported_labor
python "$example/trial.py" read "$work" "$out" --workers 26 --parts 2
python "$example/assess.py" labor "$out" --parts 2 --sample "$work"
```

The last command requires no model calls. Omit `--sample` to score
the original run without the optional passage ordering check or
the raw filings. Keep the part count consistent.
Topic names are `destocking`, `labor`, `delays`, `pricing` and `demand`.
