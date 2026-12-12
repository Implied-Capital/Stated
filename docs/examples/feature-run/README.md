# Stop a feature run and resume it

What was each company's last reported headcount? Six [synthetic annual reports](reports.json) cover three companies. Nine quarter ends per company give 27 scheduled readings. The [example](example.py) defines an employee count, schedules it and defines a second feature in hundreds of people. Only the newest annual report at each cutoff is eligible.

Start in a checkout with Stated installed in the active Python environment. These examples create separate folders under a new temporary directory.

## Replay offline

The frozen answers supply a count and an exact passage for each report. The normal single-reading code chooses the excerpt, validates the reply and writes it. No harness, credentials, network calls or model costs are involved. On macOS with Python 3.13 the three replay commands together took under a second after installation.

```bash
example="$PWD/docs/examples/feature-run/example.py"
work=$(mktemp -d)
cd "$work"
python "$example" replay --limit 1
python "$example" replay
python "$example" replay
stated --db replay/research.sqlite values employees
stated --db replay/research.sqlite feature-table --from 2024-03-31 --to 2026-03-31 --out daily.csv
```

| Run | Requests this run | Dates pending | Values held | Confirmations held |
| --- | ---: | ---: | ---: | ---: |
| Stop after one request | 1 | 23 | 1 | 3 |
| Resume | 5 | 0 | 5 | 22 |
| Repeat | 0 | 0 | 5 | 22 |

The first request gives Larch Mills 120 employees. Three later dates have no new report, so Stated confirms the reading without a request. Harbor Paper reports 90 again in 2025. That takes a request but adds only a confirmation. The graph itself tells the next run which dates remain.

Open the 2,193 data rows in `daily.csv`. For Larch Mills on June 30, 2024, `employees_as_of` is March 31 and `employees_checked` is June 30. The underlying report became available on March 15 at 13:00 UTC. The row for March 31, 2025 shows a new count of 145 and the formula gives 1.45. Inspect the supporting passage and byte offsets in the output of `values employees`.

## Try a live run

Allow about 15 minutes. Runtime and charges depend on your account, model and retries. The commands below send synthetic excerpts and instructions to a signed-in Claude Code installation and install the bundled skills. Expect six single requests, with one retry per invalid response. A usage limit can extend the run. Stated charges no separate fee.

Start again at the checkout root. Keep the live folder separate from replay.

```bash
example="$PWD/docs/examples/feature-run/example.py"
work=$(mktemp -d)
cd "$work"
python "$example" live --prepare-only
cd live
stated --db research.sqlite run-features employees --subjects-file subjects.txt --to 2026-03-31 --form annual --reading single --max-sessions 1
stated --db research.sqlite run-features employees --subjects-file subjects.txt --to 2026-03-31 --form annual --reading single
stated --db research.sqlite values employees
stated --db research.sqlite feature-table --from 2024-03-31 --to 2026-03-31 --out daily.csv
```

For Codex, replace `--reading single` on both commands with `--harness codex`. That route uses full sessions with tools, so the number of model calls may be higher. If interrupted, rerun the second command. Check `remaining` and `failed` before using the export. Compare the values to the reports. A checked quote can still be interpreted incorrectly. The fixtures test scheduling and evidence handling. For a larger run and its limitations see the [18-producer oil and gas example](../oil-and-gas/).

## Combine tables and reports

How much training did each employer report per employee? The [advanced example](advanced.py) replays the six reports, imports three annual tables of training hours and computes `training_hours / employees`. Each release arrives at 16:00 UTC on March 31 of the following year. The formula uses the latest reading of each input, so check their dates. They can refer to different years.

Start at the checkout root with Stated installed. This takes under a second on macOS with Python 3.13. All data and replies are synthetic and local. It makes zero external calls and needs no credentials.

```bash
example="$PWD/docs/examples/feature-run/advanced.py"
work=$(mktemp -d)
cd "$work"
python "$example" panel
cat panel/coverage.csv
cat panel/answer.json
```

Open `panel/panel.csv`. It contains 23 security-date pairs on nine dates from April 2024 to April 2026. The example calls `stated.market.memberships` with a calendar and [membership table](../tables/) to select listings known and active by the end of each day. Birch joins in July but only becomes known in September. Harbor drops out on January 2, 2026. The calendar samples quarter ends on the following business day. It assumes no intraday execution.

| Date | Eligible | Ratio present | Missing | Oldest headcount check in days | Latest evidence (UTC) |
| --- | ---: | ---: | ---: | ---: | --- |
| 2024-04-01 | 2 | 1 | 1 | 1 | 2024-03-31 16:00 |
| 2025-01-02 | 3 | 2 | 1 | 2 | 2024-03-31 16:00 |
| 2025-04-01 | 3 | 3 | 0 | 1 | 2025-03-31 16:00 |
| 2026-04-01 | 2 | 2 | 0 | 1 | 2026-03-31 16:00 |

Harbor starts with an unknown number of hours. Its next release reports zero, which counts towards coverage. For covered rows, `coverage.csv` gives the maximum age of the headcount check, the count with precise evidence times and the latest of those times. A recent check can confirm an old report. Inspect the individual availability columns in the panel for the underlying dates.

Ask runs once as of April 1, 2025. Larch's table row gives 1,450 hours and its report gives 145 people. The checked chart reads 10 hours per employee from the formula record. The April 2026 panel shows 12. Inspect both quotes and the record IDs in `answer.json`. Ask verifies quoted text and resolves the chart value at the cutoff. Readers still judge the interpretation. The script writes the conversation to `research.threads.sqlite` and checks that `research.sqlite` stays byte-for-byte unchanged.
