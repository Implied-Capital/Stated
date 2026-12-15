# Does a small pilot improve a generated feature?

The revised plans found 81 of 106 positive reference cases, up
from 74. They cost 19% less to read the same 512 reports across
five questions. They also produced 20% fewer definite answers.
Pricing improved on both counts. Keep a revision separate from the
original until its evidence coverage and answer rate have been checked.

## Design

We used the same [five questions and model](experiment.md). For each
question, [calibration](README.md#calibrate-before-a-full-run) used
the first 50 companies in the original hash order, with 911 reports
across 1,000 dates. No references went to the designer. For each plan
we sampled 32 candidates by the SHA-256 digest of `pilot/` followed
by the filing path. We used 16 reading workers. New rules, revised
instructions and the management discussion preference changed together.

| Question | Pilot USD | Seconds | Matches | Abstained / 32 |
| --- | ---: | ---: | ---: | ---: |
| Destocking | $0.145 | 165 | 156 → 116 | 14 → 14 |
| Delays | $0.135 | 127 | 434 → 400 | 31 → 28 |
| Pricing | $0.157 | 114 | 757 → 686 | 16 → 14 |
| Labor | $0.122 | 120 | 153 → 83 | 21 → 11 |
| Demand | $0.153 | 99 | 828 → 623 | 19 → 21 |

Arrows go from original to revised. Claude Code estimated
$0.713 for all five pilots, including retries.
The time sums the independent discovery request, the revision request
and the two reading runs. It excludes the initial designs, preparation,
screening and evaluation. We ran discovery separately and reused the
original 32 labor readings after fixing the row ordering check.

## Evidence on separate companies

The remaining 450 companies supplied 8,008 reports on 9,000 dates.
We kept 397 [earlier AI judgments](README.md#blind-review) for these issuers.
The revisions saw no reports from them. The experiments share
previously reviewed test cases and the ordering idea came from the
earlier study. This is an exploratory comparison. It cannot measure
population recall or the predictive value of a trading signal.

| Question | Positive cases | Filing selected | Passage found | Flagged | Other flagged |
| --- | ---: | ---: | ---: | ---: | ---: |
| Destocking | 15 | 11 → 10 | 6 → 6 | 9 → 9 | 0 → 3 |
| Delays | 10 | 9 → 9 | 7 → 8 | 7 → 8 | 1 → 0 |
| Pricing | 31 | 29 → 29 | 22 → 27 | 21 → 26 | 0 → 1 |
| Labor | 20 | 11 → 10 | 7 → 5 | 8 → 8 | 0 → 1 |
| Demand | 30 | 30 → 30 | 22 → 27 | 29 → 30 | 3 → 2 |

For positives the table counts reports sent, marked passages seen in
full and reports called positive. Another passage can support the same
answer. The last column counts positive calls on filings marked
`other`. Evidence disagreements require inspection. The reviewer can
miss other relevant passages.

The revisions retained 72 positives, added nine and lost two.
Pricing supplied five additions. Both losses were in labor, where
two additions left the count unchanged. Positive readings on
different meanings rose from four to seven.

The revised windows contained 73 marked passages, up from 64.
Keeping the original search terms and prioritizing management
discussion alone would have covered 75, including 27
pricing passages. This diagnostic checked passage
containment only. It cannot isolate what changed the decisions.

Agreement on clear cases sent to Haiku was 94/179 originally and
92/176 after revision, counting abstentions against agreement.
The selected cases differ. No feature met the original targets
for passage coverage and agreement.

## Reading cost

To estimate the cost per report, multiply the pilot cost per candidate
by the pilot share of reports selected. For a separate usage check we
ranked the 8,008 filing paths by SHA-256 of `test/` plus the path
and took the first 512. We used the same 512 for every question. The
forecast below uses the revised pilot only. Reading costs exclude
calibration.

| Question | Sent / 512 | Abstained | Definite | Forecast USD | Measured USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Destocking | 76 → 66 | 53 → 46 | 23 → 20 | $0.129 | $0.132 → $0.111 |
| Delays | 311 → 236 | 283 → 208 | 28 → 28 | $0.403 | $0.570 → $0.415 |
| Pricing | 436 → 415 | 228 → 183 | 208 → 232 | $0.784 | $0.948 → $0.878 |
| Labor | 94 → 57 | 67 → 32 | 27 → 25 | $0.077 | $0.160 → $0.096 |
| Demand | 463 → 399 | 179 → 249 | 284 → 150 | $0.705 | $1.070 → $0.830 |

The test used the union of the two samples and 22 reading workers.
We reused the original outputs on those same reports. We screened
the full set but did not reread every report. A definite answer
means `yes` or `other`. Skips and abstentions are separate.

Reading cost fell from $2.880 to $2.331. Definite readings fell
from 570 to 455, so cost per 1,000 definite answers rose from $5.05
to $5.12. Demand alone lost 134 definite answers, while pricing gained
24. The five revised pilots predicted $2.097 on the sample. Using
the actual screen rates on all 8,008 reports with the pilot prices
per match gave $2.234.

The revised test runs cost $2.729 including additional review filings.
With calibration, the experiment used $3.442 in new model calls.
These totals exclude the earlier baseline study.

## Reproduce

Prepare the [original sample](README.md#reproduce) and keep the
original generated panel, including all numbered directories and logs.
For example, after running the [labor benchmark](experiment.md#reproduce)
with two parts, set `baseline` to its output directory. Use a new
folder for the comparison. This invokes Claude Code on the selected
test reports and can incur charges.

```bash
example=docs/examples/inventory
python "$example/holdout.py" labor "$work" "$baseline" "$example/revised-labor.json" "$work/labor-check" --parts 2 --workers 22
```

Use the corresponding `revised-*.json` file and original part count
for the other questions. Rerunning with complete identical inputs
rechecks the saved answers. The comparison reports total cost on
the union separately from the 512-report sample. Use the screen,
pilot and review outputs together to check a revision. On later data
freeze the design before choosing a fresh evaluation period.
