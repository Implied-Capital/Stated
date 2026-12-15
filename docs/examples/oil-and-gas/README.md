# Oil and gas producers, 2025–2026

> Historical experiment. Run the commands below from the [study checkout](https://github.com/Implied-Capital/Stated/tree/15a94049a0426839858fda22450698c5b5f1be6c) to use the original readers. Current runs use [filing search](../../cli.md#read-one-filing) by default.

This example uses Stated to measure three things about 18 US oil and gas producers, every week from January 2025 to December 2026:

- how far each company's production guidance for the year has moved from the first figure it gave,
- whether it says how much drilling inventory it has left, and
- what share of its chief executive's annual bonus is tied to growing production or reserves.

It is built on the hosted [base layer](../../base-layer.md), so nothing is downloaded or indexed first: a new research folder already lists every covered company and filing, and a session fetches a filing's text when it opens it. Each week's values come only from filings published by that date, and each value links to the passages it was read from. The values describe what the companies had said. They are not tested here as predictors of anything.

| File | Contents |
| --- | --- |
| [feature-table.csv](feature-table.csv) | The exported table, with one row per company and weekday from 2025-01-06 to 2026-12-01. |
| [definitions/](definitions/) | The three feature definitions. |

## What the run produced

The table has one row per company and weekday. Here are six of the companies on 2026-12-01:

| Company | production_guidance_drift | inventory_disclosure | bonus_weight_on_growth |
| --- | --- | --- | --- |
| Antero Resources | 0.9878 | quantified | 0.25 |
| ConocoPhillips | 0.963 | not_discussed | 0.3 |
| Devon Energy | | described | 0.1 |
| Diamondback Energy | 1.0752 | quantified | 0 |
| EQT | 1.0376 | quantified | 0.1 |
| Matador Resources | 1.0412 | quantified | |

An empty cell is a null, and every null has a recorded reason. Devon's guidance drift is null because its 2026 guidance has included Coterra since May 2026, and Devon has not said what Coterra adds to the year's production. Matador's bonus weight is null because its proxy statement says no specific weight is applied to any one goal of its cash incentive plan.

This archived export predates the `_available` timestamp that current exports include for each feature. Each feature here has two date columns. `_as_of` is the date the value was written for, and `_checked` is the latest date on which it was read again or confirmed. Here is Matador's guidance drift on the days around its third-quarter 2026 earnings release, which it filed on Tuesday, 2026-11-03:

| date | production_guidance_drift | production_guidance_drift_as_of | production_guidance_drift_checked |
| --- | --- | --- | --- |
| 2026-10-30 | 1.0294 | 2026-10-05 | 2026-10-26 |
| 2026-11-02 | 1.0294 | 2026-10-05 | 2026-11-02 |
| 2026-11-06 | 1.0294 | 2026-10-05 | 2026-11-02 |
| 2026-11-09 | 1.0412 | 2026-11-09 | 2026-11-09 |

The features are read every Monday. On 2026-11-02 nothing had changed, so the value from October was confirmed. The release came out on the Tuesday, and the next Monday's reading picked it up and wrote a new value.

## How Matador's guidance drift moved through 2026

Each time Matador's guidance drift changed, the new value rested on sentences in a release:

| Value date | Value | Filing | What it says |
| --- | --- | --- | --- |
| 2026-03-02 | 1.000 | [Q4 2025 release](https://www.sec.gov/Archives/edgar/data/1520006/000162828026011137/a20251231mtdr8ker-ex991.htm), 2026-02-24 | First 2026 guidance: "209,500 to 215,000 BOE per day" |
| 2026-05-11 | 1.005 | [Q1 2026 release](https://www.sec.gov/Archives/edgar/data/1520006/000152000626000019/a20260331mtdr8ker-ex991.htm), 2026-05-06 | Range raised to 210,500 to 216,000 |
| 2026-08-10 | 1.041 | [Q2 2026 release](https://www.sec.gov/Archives/edgar/data/1520006/000152000626000036/a20260630mtdr8ker-ex991.htm), 2026-08-05 | Range raised to 218,500 to 223,500, of which "2,500 BOE per day (57% oil) attributable to the Paloma and Ridge Runner acquisitions" |
| 2026-10-05 | 1.029 | [Paloma closing release](https://www.sec.gov/Archives/edgar/data/1520006/000152000626000050/paloma_closingxpressxrelea.htm), 2026-10-05 | "today announced the closing of the previously announced acquisition of Paloma Permian LLC" |
| 2026-11-09 | 1.041 | [Q3 2026 release](https://www.sec.gov/Archives/edgar/data/1520006/000152000626000055/a20260930mtdr8ker-ex991.htm), 2026-11-03 | Range raised to 223,000 to 224,000, the increase put down to third-quarter results and fourth-quarter improvements |

The value is the midpoint of the latest guidance divided by the midpoint of the first guidance for the same year, with the effect of a completed acquisition removed when the company says how much it contributes. In August the raised range included 2,500 barrels a day from two acquisitions that had not closed, so nothing was removed and the drift was 221,000 / 212,250 = 1.041. When Paloma closed in October, the reading took the 2,500 out: 218,500 / 212,250 = 1.029. No new guidance had been given; the value moved because a deal closed. In November the range rose again for reasons the company called organic, and the drift, still without the 2,500, returned to 1.041.

The October value was written by an agent session that could see only filings published by 2026-10-05. Its record says, in part:

> Latest expectation is the midpoint of the Aug 5, 2026 total production guidance, 221,000 BOE per day, less the 2,500 BOE per day the company attributes to the Paloma and Ridge Runner acquisitions, giving 218,500 BOE per day. The company does not split the 2,500 between the two deals and Ridge Runner had not closed, so the full 2,500 is removed.

That is a judgment a reader can disagree with, and the record states it so that they can.

## What the three features measure

[production_guidance_drift](definitions/production_guidance_drift.json) is the company's latest expectation for a year's production divided by the first guidance it gave for that year. The latest expectation is the midpoint of the most recent guidance until the company reports the year's actual production, and the actual after that. When guidance is revised to include an acquisition or a sale, the agent removes the deal's effect if the company says how much it contributes. If the company doesn't say, the value is null for the rest of the year.

[inventory_disclosure](definitions/inventory_disclosure.json) records whether the company's latest annual report or quarterly earnings materials state how many drilling locations, or how many years of drilling, it has left. The value is `quantified` if either of them gives a number. It is `stopped_quantifying` if neither does but one of those documents did in the previous 18 months. Otherwise it is `described` if they discuss inventory in words, and `not_discussed` if they don't mention it.

[bonus_weight_on_growth](definitions/bonus_weight_on_growth.json) is the share of the chief executive's target annual bonus that is tied to growth in production or reserve volumes, read from a proxy statement filed in the previous 15 months. Measures per share, costs, returns and cash flow do not count as growth.

## How to reproduce the run

Start in an empty folder and copy this example's `definitions/` into it. Then run:

```bash
stated init --catalog --layer oil-and-gas
for cik in 1433270 1841666 1509589 858470 895126 1163165 1658566 1090012 1539838 \
           821189 33213 4447 1520006 797468 1486159 1792580 315852 1602065; do
  stated list --kind Entity --where cik=$(printf '"%010d"' $cik)
done | python -c "import json, sys
for line in sys.stdin: print(json.loads(line)['records'][0]['id'])" > subjects.txt
for k in production_guidance_drift inventory_disclosure bonus_weight_on_growth; do
  stated define-feature --input definitions/$k.json
  echo '{"every": "week", "start": "2025-01-06"}' | stated schedule-feature $k --input -
done
ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0 stated run-features \
  production_guidance_drift inventory_disclosure bonus_weight_on_growth \
  --subjects-file subjects.txt --to 2026-12-01 --workers 6 \
  --form 10-K --form 10-Q --form "DEF 14A" --item 2.02 --item 7.01 \
  --author feature-run/claude-haiku-5-5
stated feature-table --subjects-file subjects.txt --from 2025-01-06 --to 2026-12-01 \
  --every weekday --out feature-table.csv
```

`stated init --catalog` creates the folder from the base layer's catalog, which took five seconds here. Every agent session used Claude Code with Claude Haiku 5.5. `STATED_RERANKER=0` turns document search off, so the sessions listed each company's filings and opened the ones they needed; with search on, a session can also ask a question of a company's filings, which needs the key the [base layer guide](../../base-layer.md) describes. The `--form` and `--item` options open a session only on a week with a new annual or quarterly report, proxy statement, or 8-K reporting results (item 2.02) or a disclosure under Regulation FD (item 7.01). Other weeks confirm the latest values without one.

## How the companies were chosen

The companies are every SEC filer with industry code (SIC) 1311, crude petroleum and natural gas, and total assets of at least $3 billion at the end of 2021, that was a member of the Russell 1000 in December 2024, the month before the first date. That is 18 companies, all in the base layer. The list was fixed before the run's first date, so a company that was acquired later stays in: Hess, which Chevron bought in July 2025, has values until then.

The run opened 316 sessions. On every other company-week it confirmed the existing values without one. The sessions wrote 215 values, each linked to at least one quoted passage, and none cites a filing published after its date.

The definitions were written on 2026-10-30, so all but the last five weeks are dated before them, and the example does not show whether the features are free of hindsight. The [feature guide](../../features.md#lookahead-what-stated-handles-and-what-it-doesnt) explains what would.

## Limitations

The `subject` column carries each company's name as the base layer has it, which is the name on its earliest filing since 2016. Coterra appears as Cabot Oil & Gas, Expand Energy as Chesapeake Energy, Civitas as Bonanza Creek, Chord as Oasis Petroleum, and Permian Resources as Silver Run Acquisition Corp. `subject_id` is the company's ID in the base layer and does not change.

`_checked` keeps advancing after a company stops filing, because each week without a new filing confirms its latest values. Hess still shows values checked on 2026-11-30. Its `_as_of` dates show when the values were last written.

A session opens only on the forms and items the run counts. Guidance changed in an 8-K under another item is read at the company's next counted filing, not the week it appears.

`inventory_disclosure` can move back and forth for a company whose releases state a count of drilling locations in some quarters and not others. Devon's value changes four times in two years for that reason.

## Measure reading time and tokens

The [benchmark setup](prepare_benchmark.py) downloads three proxy statements
from [Stated's SEC compilation](https://statedlabs.com/data/), checks the
Markdown hashes and creates three copies of a local database. Each has just
one proxy per company and the same bonus definition due on May 4, 2026.
Run from a checkout with Stated installed. Use a fresh folder outside the
checkout. Setup needs no model. The three runs below install the bundled
skills and use your signed-in Claude Code account. They can incur charges.

```bash
work=$(mktemp -d)
python docs/examples/oil-and-gas/prepare_benchmark.py "$work/proxies"
cd "$work/proxies"
export ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0

measure_bonus() {
  name=$1
  shift
  stated --db "$name.sqlite" run-features bonus_weight_on_growth \
    --subjects-file subjects.txt --to 2026-05-04 --form "DEF 14A" \
    --workers 3 --session-minutes 3 --author pilot/claude-haiku-5-5 "$@" \
    > "$name.json" 2> "$name.jsonl"
  cat "$name.json"
  stated --db "$name.sqlite" values bonus_weight_on_growth > "$name-values.json"
}

measure_bonus single --reading single
measure_bonus targeted --reading single \
  --ask "annual incentive plan production volumes reserves target weight" \
  --ask "annual cash bonus individual goals discretion performance weights weightings" \
  --ask "CEO bonus corporate scorecard financial operational metrics payout targets"
measure_bonus session --reading session
```

The single readings use local keyword search. The first uses the start of
the instructions and the second uses three questions. The full sessions
read the same filings with Stated's tools. Compare the [usage summaries](../../cli.md#measure-a-feature-run),
check for remaining work and inspect the quotes in each values file.
Save the first outputs before rerunning a command to resume it.

Check for 10% on [APA](https://www.sec.gov/Archives/edgar/data/1841666/000119312526149453/apa-20260409.htm)
(net production), zero on [Range](https://www.sec.gov/Archives/edgar/data/315852/000119312526134699/rrc-20260325.htm)
(cost per unit of production measures efficiency) and unknown on
[Matador](https://www.sec.gov/Archives/edgar/data/1520006/000152000626000013/mtdr-20260429.htm)
(no individual weights). These three cases exercise different answers.
They cannot establish accuracy across issuers or throughput on a long backfill.

An earlier run on December 14, 2026 used Claude Code 2.1.341 with Haiku 5.5 and
three workers. Counts and reported costs cover all three companies together.
The input column excludes cache writes and reads, which are shown separately.

| Reading | Seconds elapsed | Turns | Input | Cache writes | Cache reads | Output | Reported USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Single | 5.8 | 3 | 6 | 69,335 | 1,947 | 1,938 | 0.0216 |
| Single with three questions | 5.6 | 3 | 6 | 58,902 | 1,947 | 2,159 | 0.0184 |
| Full session | 46.3 | 38 | 66 | 131,154 | 1,281,004 | 25,039 | 0.0528 |

All three runs returned the expected values. Both single runs omitted the
fiscal period and the reason for Matador's unknown. Their APA quote named
the metric but omitted its weight. Full sessions recorded the periods and
cited Matador's explanation. Check the surrounding table for APA in all
three cases. Quote matching alone cannot validate the interpretation.

In a separate pilot, one full session reported a file permission prompt and
left its value pending. Including the resume, that comparison took 110.1
seconds of full-session runs and reported $0.0792 for four calls.

### Checking evidence with numbered passages

Single readings now select supporting passages by number. On the same
three proxies, the targeted run took 13.0 seconds, used 5,989 output
tokens and reported $0.0203. It recorded FY2025 for each value and cited
APA's 10% weight, Range's scorecard and Matador's statement that it
assigns no specific weights. An experiment asking the model to copy the
supporting passages took 17.7 seconds and 11,177 output tokens.

The default search got the same values but missed Matador's explicit
statement. It explained that the excerpt lacked weights. The two runs
also disagreed by a day on Range's expiry. Check the retrieved passages
and dates before carrying these readings forward.

### Measure a 100-week backfill

The [filing list](proxies.csv) pins 50 public proxies by acceptance time,
SEC path and SHA-256 of the Markdown from Stated's SEC compilation.
For each of the 18 companies it includes the latest proxy at the first
cutoff and each new one through the last cutoff. Company names here
follow the filing index. Match companies by CIK when a name differs from
the older table.

Run from a checkout with Claude Code signed in. Setup downloads the
filings without model calls. The timed run uses your account and can incur
charges. Use the same options to resume and save the first logs separately.

```bash
work=$(mktemp -d)
python docs/examples/oil-and-gas/prepare_benchmark.py "$work/history" --history
cd "$work/history"
ANTHROPIC_MODEL=claude-haiku-5-5 STATED_RERANKER=0 stated --db single.sqlite \
  run-features bonus_weight_on_growth --subjects-file subjects.txt \
  --to 2026-11-30 --workers 4 --session-minutes 3 --reading single \
  --form "DEF 14A" --max-age-months 15 --author pilot/claude-haiku-5-5 \
  --ask "annual incentive plan production volumes reserves target weight" \
  --ask "annual cash bonus individual goals discretion performance weights weightings" \
  --ask "CEO bonus corporate scorecard financial operational metrics payout targets" \
  > summary.json 2> readings.jsonl
cat summary.json
stated --db single.sqlite values bonus_weight_on_growth > values.json
```

One local run on December 14, 2026 completed all 1,800 company-weeks in
155 seconds after setup. Claude Code 2.1.341 reported 50 Haiku 5.5 calls,
100 uncached input tokens, 948,845 cache writes, 32,450 cache reads,
114,963 output tokens and $0.3335 estimated cost. There were 1,746
confirmations and four expirations without model calls. All 50 readings
had supporting passages, with 103 verified byte ranges in total. One
unknown lacked a fiscal period.

The single readings agreed with the older full-session table for 45 of 50
filings, including 13 shared unknowns. This measures agreement only.
All five differences were unknowns where the earlier table had a number.
For two ConocoPhillips proxies and one EOG proxy, the question left open
how to treat a combined weight covering both growth and other metrics.
One ConocoPhillips answer that agreed with the table used a 30% ceiling
as the value. Specify how to treat undisclosed splits before a new run.
For Chord and Range the excerpts missed weights. Check which passages the
questions retrieve. Separately, the 15-month rule stopped carrying Hess's
25% forward for the final 22 weeks after its last proxy aged out.
