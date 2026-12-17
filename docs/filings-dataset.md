# The SEC filings dataset

Annual and quarterly reports, proxy statements and 8-Ks with their press releases, as Markdown. Every filing goes through one parser built for SEC documents: tables keep their rows and columns, and headings nest the way the filing does.

| | |
| --- | --- |
| Forms | 10-K, 10-Q, DEF 14A, and 8-K with its exhibit 99s |
| Companies | Every domestic SEC filer that has been a member of the Russell 1000 at any time since 2016 |
| History | From January 1, 2016 |
| Updated | Every weekday, within hours of the day's last filing |
| Comes as | One Markdown file per document, or Parquet per form and year |

You do not need to download any of this to build features. Stated's [base layer](base-layer.md) is built from this dataset, already split into passages and indexed, so a feature can search a company's documents and cite them as of any date. The files are for everything else: your own models, your own pipeline, or checking a passage a [published feature](published-features.md) rests on against the document it came from.

## Fetch one filing

A document's address is the SEC's own path for it, under `data.statedlabs.com`, with `.md` added.

```text
https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm
https://data.statedlabs.com/edgar/data/320193/000032019324000123/aapl-20240928.htm.md
```

```bash
curl https://data.statedlabs.com/edgar/data/320193/000032019324000123/aapl-20240928.htm.md
```

The reply is plain Markdown under a short header that says what the document is.

```yaml
---
company: "Apple Inc."
tickers: ["AAPL"]
cik: "0000320193"
form: "10-K"
document: "10-K"
accession: "0000320193-24-000123"
filed: "2024-11-01"
accepted: "2024-11-01T10:01:36.000Z"
period: "2024-09-28"
fiscal_year: 2024
fiscal_period: "FY"
source: "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm"
parser: "0.3.4"
---
```

The company name and tickers are the filer's on the filing day, never ones it took later: a filing Facebook made in 2019 says Facebook, not Meta. An 8-K has `items` in place of the fiscal lines, the numbers of the items it reports under.

An address we do not hold answers 404. That means the filing is outside the [coverage](#coverage), or newer than the set.

For example, this table from Apple's fiscal 2024 annual report arrives as follows.

```markdown
##### Products and Services Performance

The following table shows net sales by category for 2024, 2023 and 2022 (dollars in millions):

|  | 2024 | Change | 2023 | Change | 2022 |
| --- | ---: | ---: | ---: | ---: | ---: |
| iPhone | $201,183 | —% | $200,583 | (2)% | $205,489 |
| Mac | 29,984 | 2% | 29,357 | (27)% | 40,177 |
| iPad | 26,694 | (6)% | 28,300 | (3)% | 29,292 |
| Wearables, Home and Accessories | 37,005 | (7)% | 39,845 | (3)% | 41,241 |
| Services (1) | 96,169 | 13% | 85,200 | 9% | 78,129 |
|   Total net sales | $391,035 | 2% | $383,285 | (3)% | $394,328 |
```

## Find filings

### By company

`companies.json` lists every company with its SEC number (CIK) and its name and tickers as of its latest filing. `companies/<CIK>.json` lists one company's documents, oldest first, each with its form, the time it was accepted, what it reports on and its path. That is enough to pick out a company's second-quarter report of a year, or its results announcements (8-Ks with item `2.02`), without opening a document.

```bash
curl https://data.statedlabs.com/companies/0000320193.json
```

```json
{
 "cik": "0000320193",
 "tickers": ["AAPL"],
 "company": "Apple Inc.",
 "documents": [
  {
   "form": "10-K",
   "document": "10-K",
   "accession": "0000320193-24-000123",
   "filed": "2024-11-01",
   "accepted": "2024-11-01T10:01:36.000Z",
   "period": "2024-09-28",
   "fiscal_year": 2024,
   "fiscal_period": "FY",
   "path": "edgar/data/320193/000032019324000123/aapl-20240928.htm.md",
   "source": "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm"
  }
 ]
}
```

### Across companies

`index.parquet` has a row for every document and no text, so it can be queried where it sits. This asks what Apple had filed by a moment in time.

```sql
-- DuckDB
SELECT form, document, accepted, source
FROM 'https://data.statedlabs.com/index.parquet'
WHERE cik = '0000320193'
  AND accepted <= TIMESTAMPTZ '2020-03-31 20:00:00+00'
ORDER BY accepted;
```

## Download everything

The whole set is one Parquet file per form and year of filing, one row per document, ordered by the time the SEC accepted it. `release.json` names every file and the last filing date covered.

```text
filings/10-K/2016.parquet … 2026.parquet
filings/10-Q/2016.parquet …
filings/8-K/2016.parquet …        an 8-K's exhibits ride with it
filings/DEF-14A/2016.parquet …
index.parquet
release.json
```

```python
import pandas as pd

reports = pd.read_parquet("https://data.statedlabs.com/filings/10-K/2024.parquet")
row = reports.iloc[0]
print(row["company"], row["accepted"], len(row["text"]))
```

## Columns

| Column | Type | Contents |
| --- | --- | --- |
| `id` | string | Accession number and the document's file name. Unique. |
| `accession` | string | The filing's accession number. An 8-K and its exhibits share one. |
| `cik` | string | The filer's SEC number, ten digits. Match companies on this. |
| `tickers` | list of strings | The company's tickers on the filing day, in capitals without punctuation (`BRKB`): the ones the filing tags on its own cover or, where it tags none, the ones the index held the company under at the month end before. Empty when neither gives one. Tickers change and are reused, so treat them as labels. |
| `company` | string | The filer's name on the filing day, as the SEC's index lists the filing. A company that later changed its name keeps the old one on its earlier filings. |
| `form` | string | `10-K`, `10-Q`, `8-K` or `DEF 14A`. |
| `document` | string | The document's type within the filing: the form itself, or `EX-99.1`, `EX-99.2` and so on. |
| `filed` | date | The filing date the SEC gives. |
| `accepted` | timestamp, UTC | When the SEC accepted the filing. |
| `period` | date | The period the filing reports on, as the filer gave it to the SEC: the last day of the fiscal year or quarter for a 10-K or 10-Q, the day of the earliest event for an 8-K. Empty for a proxy statement. |
| `fiscal_year` | integer | For a 10-K or 10-Q, the fiscal year it reports on, as the filer tagged it. The numbering is the filer's own: a year ending in January 2025 is 2024 to some companies and 2025 to others. |
| `fiscal_period` | string | For a 10-K or 10-Q, the part of that year: `FY`, `Q1`, `Q2` or `Q3`. |
| `items` | list of strings | For an 8-K and its exhibits, the numbers of the items it reports under: `2.02` is results of operations, `5.02` a change of directors or officers. Empty for other forms. |
| `other_ciks` | list of strings | The other companies in this set the same filing was made for, as when a parent and its subsidiary report in one filing. The filing has one row, and is in each company's list. |
| `source` | string | The document's address on sec.gov. |
| `parser` | string | The version of the parser that wrote the text. |
| `text` | string | The document as Markdown. Not in `index.parquet`, which has `characters` and `file` in its place. |

**Right or empty.** Filers supply the period and fiscal labels themselves and sometimes get them wrong: the filing date given as the period, a quarter tagged as the one before. Each is kept only when something else bears it out. A report's period must match the last day its own figures are tagged for, its quarter must be the number of quarters since the company's last year end, and its year must follow from the year on the company's last annual report. Otherwise the field is empty, as the fiscal year and period are for about one report in twenty. `period` and `form` still say which report it is.

## Coverage

| Form | What it is | Documents |
| --- | --- | --- |
| `10-K` | Annual report | The report itself. |
| `10-Q` | Quarterly report | The report itself. |
| `8-K` | Current report | The report and each exhibit 99 filed with it: results press releases, investor letters and other announcements. |
| `DEF 14A` | Proxy statement | The statement itself. |

The companies are every domestic SEC filer that has been a member of the Russell 1000 at any time since 2016, with all of its filings of these forms from January 1, 2016. New filings are added every weekday, within hours of the day's last filing.

## How the text is parsed

Filings are written for people and marked up by typesetting software. A table arrives as hundreds of nested tags, with a dollar sign in one cell, the figure in the next and the closing bracket in a third. The parser reads each document's HTML and decides everything from how the filer marked it up: tags, styles, where cells sit, and the SEC's own inline XBRL tags. It does not go by what the words say. It is deterministic, so the same filing always gives the same Markdown, and each document names the parser version that wrote it. Nothing is left out but page numbers and running headers.

Markdown is the plainest text that still keeps a document's shape. Apple's 2024 annual report is 1.5 MB as filed and 0.2 MB as Markdown, so it takes about a seventh of the room in a model's context.

No model rewrites anything. The words and figures are the filer's. For some tables whose markup gives no sign of which rows are headings, a small model was shown the first rows and asked how many are a title and how many are column headings. Its answer moves the heading line and nothing else.

Every document is checked, with no model involved.

- **Nothing lost.** Each stretch of 60 or more letters and digits in the filing as filed must appear in the Markdown. Every document in the set passes.
- **Figures under the right period.** In filings with inline XBRL, each tagged figure names its period, and a table's figures must agree about time the way the table is laid out.

## Known limits

- Some tables have no column headings. Most have none in the filing either (lists set in columns, contents pages, forms). Some have headings the markup does not set apart, and those stay as ordinary rows.
- Images and charts are left out without a marker. Exhibits filed as scans or PDFs are not included.
- Footnote markers are kept as text and are not linked to their footnotes.
- Amended filings (10-K/A, 10-Q/A, 8-K/A) and exhibits other than exhibit 99 are not included.
- Companies that file only foreign forms (20-F, 40-F, 6-K) are not covered.
- `tickers` is empty where no ticker is known for the filing day: mostly filings made before filers began tagging their covers, around 2020, by companies that were not in the index that month. It lists only share classes the index has held.

## Point in time

Every document carries the moment it became public, in UTC. Decide what was known when from that, not from the date printed on the document. For SEC filings it is `accepted`, when the SEC took the filing and published it: a filing accepted after 5:30 pm in New York is given the next business day as its `filed` date, and a results press release accepted at 4:05 pm was public before the next day's open.

The companies are an index's members month by month, not today's list. A company that was acquired or dropped out years ago is here with everything it published, so a backtest built on this data does not leave out companies that were later acquired or dropped.

## License

The documents are public, and each one links back to its original. The conversion and the compiled sets are released under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): use them for anything, with credit to Stated.

Not affiliated with or endorsed by the U.S. Securities and Exchange Commission or FTSE Russell. Russell 1000 is a trademark of its owner and is used here only to say which companies are covered.
