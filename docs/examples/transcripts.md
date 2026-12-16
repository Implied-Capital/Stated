# From earnings calls to a guidance range

How much room did management leave between the low and high ends of
full-year adjusted earnings guidance? A dollar of spread means something
different at $2 and $20 per share. Divide the spread by the midpoint.

## Run offline

```bash
stated examples transcripts
```

This imports two short invented calls into a temporary database, then
calculates relative widths from [numeric summaries of eight real calls](../../stated/samples/guidance.csv).
Each summary links to the source. The package contains no licensed transcript text.

```python
from stated.examples import guidance, relative_width

for (name, period), rows in guidance().groupby(["company", "period"]):
    width = relative_width(rows)
    print(name, period, "unknown" if width is None else f"{width:.1%}")
```

- [General Motors](https://www.fool.com/earnings/call-transcripts/2023/01/31/general-motors-gm-q4-2022-earnings-call-transcript/)
  gave an FY2023 adjusted EPS range of $6–$7. The spread of $1 divided by
  $6.50 gives **15.4%**.
- [HPE](https://www.fool.com/earnings/call-transcripts/2019/08/27/hewlett-packard-enterprise-company-hpe-q3-2019-ear.aspx)
  gave both GAAP and non-GAAP ranges. The adjusted calculation uses only
  $1.72–$1.76, for **2.3%**. Two accounting bases on one call stay separate.
- [Accenture](https://www.fool.com/earnings/call-transcripts/2021/09/23/accenture-plc-acn-q4-2021-earnings-call-transcript/)
  gave $9.90–$10.18 without labeling that range as adjusted in the passage.
  Its adjusted width stays **unknown**. The calculation also skips ranges
  with missing or reversed endpoints or a nonpositive lower bound.

These eight calls were selected to develop the example. A company can
narrow its range as the year progresses. Compare similar fiscal horizons
and review the underlying measures before interpreting differences.

## Load your files

You can run the rest of this example with the invented excerpts. Assign
a fictional CIK to exercise the same period joins as real companies.

```python
from stated import Documents
from stated.examples import transcripts

calls = Documents("earnings call", db="research-calls.sqlite")
frame = transcripts().drop(columns="subject").assign(cik=7, company="North")
print(calls.add(frame))
print(calls.search("EPS guidance", as_of="2025-03-31")[["title", "text"]])
```

To use real calls, replace `frame` with a DataFrame or use
`calls.add("calls.csv")` in a fresh database. Put a CSV like this alongside
UTF-8 files you have permission to process.

```csv
cik,company,available,path
0000000007,North,2025-02-12T22:15:00Z,calls/north-fy24-q4.txt
0000000007,North,2025-05-07T21:00:00Z,calls/north-fy25-q1.md.gz
```

The sample filenames and CIK are invented. Use the time the transcript
became available to your process. An earnings release can precede both
the call and the transcript. Add `publisher`, `title` and `url` when known.

For a vendor DataFrame, rename the issuer ID, release time and body columns
to `cik`, `available` and `text`. See [all import options](../python-api.md#bring-your-own-documents).

## Extract the ranges

After local import, the following preview and run send selected passages
to Claude Code (Haiku 5.5). Check that your license permits that use.
Charges may apply. Search runs locally using the text of the question.

```python
from stated import TableFeature

guidance = TableFeature(
    "eps_guidance",
    "What full-year EPS (earnings per share) guidance ranges did management give? "
    "Read current low and high in USD per share. Use the guidance year as period. "
    "One row per basis. Use adjusted only for explicitly adjusted or non-GAAP EPS, "
    "GAAP only when explicitly labeled, otherwise unspecified. Exclude prior ranges, "
    "quarterly figures and analyst estimates. Omit incomplete ranges.",
    {"basis": ["adjusted", "GAAP", "unspecified"], "low": float, "high": float},
    key="basis", documents=calls,
)

sample = guidance.preview(ciks=[7], as_of="2025-03-31")
print(sample[["period", "basis", "low", "high", "evidence"]])
```

Verify the year and both endpoints against the evidence. The guidance
year can differ from the quarter discussed on the call. When ready, run
the feature and use the same calculation as the offline example.

```python
from stated.examples import relative_width

plan = dict(ciks=[7], start="2025-01-01", end="2025-06-30")
print(guidance.estimate(**plan, sample=sample))
ranges = guidance.run(**plan)
width = guidance.reduce(relative_width).compute("relative_width")
print(width[["company", "date", "period", "relative_width"]])
```

In the invented calls the midpoint stays at $4.20, while the width falls
from 9.5% in March to 4.8% in June. Change the CIKs and dates for your files.

A schedule reads the latest matching document
at each cutoff. Use daily cutoffs or [dated membership](../python-api.md#estimate-and-run-a-feature)
to cover more releases. Only one document per company per UTC day can be
the latest. The schedule reuses completed readings. The formula reads saved
values without another model call.
