# Published features

Features we have defined and run ourselves, ready to download. Each value comes with the passages it rests on. To define your own, start with the [README](../README.md#create-a-feature).

| Feature | Value | Read from | History | Updated |
| --- | --- | --- | --- | --- |
| [`organic_revenue_growth`](#organic-revenue-growth) | A fraction: 0.04 is 4% | Results releases, 10-Qs and 10-Ks | From December 1, 2025 | Every weekday, within hours of the day's last filing |
| [`business_mix`](#business-mix) | The share of revenue the lines account for: 1 when all of it is placed | Annual reports (10-K) | From March 31, 2018 | At each quarter end, from the annual reports filed since the last |

Both cover Russell 1000 members, month by month. To load them into a research folder with their evidence, see [reading a published release](features.md#read-a-published-release).

## Organic revenue growth

Year-over-year revenue growth in the latest quarter, with three effects taken out: currency moves, acquisitions and divestitures, and a quarter that ran a week longer or shorter than the one a year earlier. Companies that report organic growth each define it their own way, so their figures can't be compared. This one is measured the same way for every company.

For example, Procter & Gamble's quarter ended September 30, 2026 reads 4.0% with basis `company_reported`. It could be known from October 22, 2026, 20:10 UTC, when the SEC accepted the 10-Q. One of its passages:

> Organic sales, which exclude the impacts of foreign exchange and acquisitions and divestitures, also increased four percent

### Definition

The year-over-year change in a company's total revenue for its latest reported fiscal quarter, with three effects taken out and no others.

- **Currency.** The translation into the reporting currency of revenue earned in other currencies.
- **Businesses bought or sold.** Revenue of a business acquired less than twelve months before is removed from the current quarter, and revenue of one sold or exited from both. Only a deal completed by the quarter's last day counts.
- **An extra week.** When the quarter has a week more or fewer than the same quarter a year earlier.

Price, volume and mix all stay in. Where a company states its own organic figure that excludes exactly these, it is used as given. Where its figure also leaves out something else, such as a product line or fuel pass-through, that is added back when the filings give its size. Where it states none, the value is built from reported growth and each effect the filings quantify.

The value is empty when no quarterly results were visible, or the company had no revenue a year earlier. `definition.json` holds the full instructions as the reader was given them. They were written before any value and are the same for every company and date.

### How each value was arrived at

Each row says so in its `basis` column.

| `basis` | Meaning |
| --- | --- |
| `company_reported` | The company states a total-company figure excluding exactly the effects that apply, and it was used as given. |
| `assembled` | Built from disclosed pieces, and every effect the filings say moved revenue was quantified. |
| `unadjusted` | The filings quantify none of the three effects and attribute no part of the change to any, so it is reported growth. |
| `partly_adjusted` | The filings say an effect moved revenue without giving its size, so the value still contains it. `text` names the effect. |
| `not_determinable` | Results are visible but the company had no revenue a year earlier, so the value is empty. |

A model can use `basis` to weight or filter: a `partly_adjusted` value for a company that just closed a large acquisition is closer to reported growth than to organic.

### Coverage

Every domestic SEC filer that was a member of the Russell 1000 at any time from December 2025, with a value from December 1, 2025 on. A value appears on the day a company's results release, 10-Q or 10-K arrives, and stands until the next one. Companies that file only foreign forms (20-F, 40-F, 6-K) are not covered.

### Known limits

- The values are read by an LLM, which can make mistakes. Every value comes with its passages so that any one can be checked, and the definition leaves the reader as little judgment as we could manage. Read twice independently, most values come out the same; the largest differences were in quarters with a large acquisition, where one reading removed it and the other did not.
- The value is only as good as the disclosure. A company that says an acquisition added to revenue without saying how much gets `partly_adjusted`, and its value still contains the acquisition.
- Growth from a small base is large: a company that has just begun to earn revenue, or has absorbed a business many times its size without giving its contribution, can show growth of thousands of percent. The values are as read and are not capped.
- A results release that the [filings dataset](filings-dataset.md) does not hold, such as an exhibit filed as a scan, cannot be read. The value then arrives with the 10-Q or 10-K.

## Business mix

What a company sells, as shares of its revenue across one fixed list of business lines. Industry codes give a company one label. This gives each of its businesses a line and a size, the same lines for every company, so two companies can be compared by how much of what they sell is the same.

For example, Walt Disney's fiscal year ended September 27, 2025 has three lines. It could be known from November 13, 2025, 11:44 UTC, when the SEC accepted the 10-K.

| Share | Line | Passage |
| ---: | --- | --- |
| 38% | `live_entertainment_sports_parks` | The Experiences segment primarily generates revenue from the sale of tickets for admissions to theme parks |
| 35% | `streaming_studios` | Disney+: a global direct-to-consumer (DTC) service that primarily offers general entertainment and family programming |
| 27% | `tv_networks_broadcasting` | Linear Networks, which primarily generates revenue from affiliate fees and advertising |

### Definition

A company's revenue for the latest fiscal year its annual report covers, split across a fixed list of 159 business lines. A line is something a company sells, described narrowly enough that two companies in the same line face much the same demand and costs: `cloud_infrastructure_services`, `regional_banks`, `beer`.

- **From the company's own segments.** Each reported segment, or its revenue by product where that is finer, goes to the one line that best describes what it sells. A segment is split across lines only where the report gives the figures to do it.
- **Shares of revenue from outside customers.** For a bank, insurer or other financial company, shares of total net revenue. Corporate items and eliminations are left out.
- **At most six lines.** Anything under 5% is folded into the closest line already used.
- **A company keeps its lines.** Each reading is shown the lines the company already stands under, and keeps a business under its line unless the report shows the business itself changed.

`definition.json` holds the list of lines, what each covers, and the full instructions as the reader was given them, with the rules for cases that could go to more than one line. They are the same for every company and date.

### The lines of a row

Each row carries the company's lines as they stood on its date, in `members`, largest first.

| Field | Contents |
| --- | --- |
| `member` | The business line's key, one of the list in `definition.json`. |
| `value` | Its share of revenue, a fraction. |
| `since` | The date from which the line has stood at this share. A line whose share moved by less than half a percentage point keeps its earlier date and value. |
| `evidence` | The passages it rests on, with the same fields as the row's own `evidence`, which holds every line's passages together. |

```python
import pandas as pd

mix = pd.read_parquet("https://data.statedlabs.com/features/business_mix/values.parquet")
row = mix[mix["cik"] == "0001744489"].iloc[-1]
for line in row["members"]:
    print(line["member"], line["value"], line["evidence"][0]["quote"])
```

A company gets a new row when a line is added, dropped or changes its share. A row's `value` is the total of its lines.

### Coverage

Domestic SEC filers that were members of the Russell 1000 at any time from 2018, with a value from March 31, 2018 on. The value is empty until a company's first annual report is visible.

The feature is read at quarter ends: an annual report changes the value on the first quarter end after it is filed, not on its filing day. `available` still gives the moment the report became public. Companies that file only foreign forms (20-F, 40-F) are not covered.

### Known limits

- The values are read by an LLM, which can make mistakes. Every line comes with a passage so that any one can be checked. Read a second time independently, most companies get the same largest line; where two readings differ it is usually over which of two close lines a business belongs to, not over the figures.
- The list of lines was written in December 2026. The values are point in time, but the choice of lines is not: the list was written knowing which businesses came to matter, so a backtest on it is an upper bound.
- A reading sees an excerpt of the annual report, the passages on its segments and revenue, not the whole document.
- Because a company keeps its lines, a wrong first choice of line can persist until a report shows the business changed.
- Service, parts and software sold for a product a company makes go under the product's line, not under a services or software line.

## Files

A feature is a folder under its key at `https://data.statedlabs.com/features/<key>/`.

| File | Contents |
| --- | --- |
| `values.parquet` | Everything: a row per company and date the value changed. |
| `companies/<CIK>.json` | One company's rows, oldest first, with the same fields. |
| `definition.json` | The instructions the reader followed, word for word, and the value's type. |
| `members.json` | First and last membership months for listed issuers. |
| `release.json` | The first and last date covered. |

```python
import pandas as pd

growth = pd.read_parquet("https://data.statedlabs.com/features/organic_revenue_growth/values.parquet")
row = growth[growth["cik"] == "0000080424"].iloc[-1]
print(row["company"], row["period"], row["value"], row["basis"])
print(row["evidence"][0]["quote"])
```

## Columns

| Column | Contents |
| --- | --- |
| `cik` | The filer's SEC number, ten digits. Match companies on this; it is the same number the [SEC filings](filings-dataset.md) carry. |
| `company` | The company label on this reading. Use the CIK to identify the issuer. Check joint filings for the entity the figures describe. |
| `tickers` | Ticker labels on this reading. A ticker can change or be reused. |
| `date` | The date the reading is as of. The reader saw only documents public by the end of this day. |
| `available` | When the latest document the value rests on became public, in UTC. For a filing, that is when the SEC accepted it. |
| `period` | The fiscal period described, in the company's own calendar, as `FY2026Q2`. |
| `value` | The value, of the type the feature's definition gives. Empty when the documents visible on the date do not give it. |
| `text` | The reader's account of how it arrived at the value and where each part is stated. |
| `evidence` | Each passage the value rests on: `quote`, `start_byte` and `end_byte` within the document's Markdown, the document's `form`, `document`, `accession` and `accepted` time, its `source` on sec.gov and its `path` in the filings dataset. |
| `definition` | The ID of the definition the reader followed. |
| `written` | When the reading was made, in UTC. |

A feature can add columns of its own, described in its section above. Rows are ordered by company, then date. To build a daily series, carry the latest eligible reading forward until the next reading, including an explicit unknown. Check the age of the evidence.

## One company

```bash
curl https://data.statedlabs.com/features/organic_revenue_growth/companies/0000080424.json
```

```json
{
 "cik": "0000080424",
 "company": "PROCTER & GAMBLE Co",
 "tickers": ["PG"],
 "feature": "organic_revenue_growth",
 "values": [
  {
   "date": "2026-10-22",
   "available": "2026-10-22T20:10:33Z",
   "period": "FY2027Q1",
   "value": 0.04,
   "basis": "company_reported",
   "text": "P&G organic revenue growth for fiscal Q1 2027 (July to September 2026), year over year: 4.0%, as the company reports it …",
   "evidence": [
    {
     "form": "8-K",
     "document": "EX-99.1",
     "accepted": "2026-10-22T11:02:49Z",
     "source": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000250/fy2627q1jas8-kexhibit991.htm",
     "path": "edgar/data/80424/000008042426000250/fy2627q1jas8-kexhibit991.htm.md",
     "quote": "Organic sales, which exclude the impacts of foreign exchange and acquisitions and divestitures, also increased four percent",
     "start_byte": 2613,
     "end_byte": 2736
    }
   ]
  }
 ]
}
```

Append `path` to `https://data.statedlabs.com/`. Offsets count UTF-8 bytes from the start of the Markdown body after the metadata header, up to but excluding `end_byte`. Some passages lack offsets. Use `stated check-release` to identify repeated or missing text before importing.

## Point in time

The reading date, reporting period and time the evidence became public can differ. The P&G example above shows one passage. The full reading also cites a [10-Q](https://www.sec.gov/Archives/edgar/data/80424/000008042426000256/pg-20260930.htm) accepted at 20:10:33 UTC, after the regular US close that day. Compare `available` with your decision time. Treat missing times as unknown.

Agents read historical filings after the fact. A model may remember later events, and definitions chosen in hindsight can favor patterns that already played out. We ask for descriptions backed by evidence. [Our paper](https://statedlabs.com/task-design-lookahead-bias.pdf) studies how task design affects lookahead bias.

Check `members.json` for first and last membership months. Gaps and missing issuers are possible. Supply dated membership and security mappings for your own universe.

## License

The values, the readers' accounts and the compiled sets are released under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): use them for anything, with credit to Stated. The quoted passages are from public documents, and each links back to its original.

These are descriptions of what companies disclosed, not investment advice. Not affiliated with or endorsed by the U.S. Securities and Exchange Commission or FTSE Russell. Russell 1000 is a trademark of its owner and is used here only to say which companies are covered.
