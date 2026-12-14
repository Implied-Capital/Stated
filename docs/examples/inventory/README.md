# Customer inventory drag in 500 companies over five years

Did the latest quarterly or annual filing say customers were drawing
down inventory and hurting the issuer's sales, shipments, volume, orders
or demand? The [definition and screen](panel.py) are fixed across issuers.
A supply constraint, a risk warning or lower inventory on the issuer's
own books alone cannot establish this effect.

## Sample

Use Stated's SEC Markdown compilation and index from the
[base data](https://statedlabs.com/data/) (CC BY 4.0). The trial used
index SHA-256 `2512451d36ef5248560d794fd728eb1661785ec8a821f22aeb32670d4632f670`.
The script checks a digest of the selected rows so subsequent additions
outside the study period need not invalidate the sample.

Order the 1,287 companies with a 10-K accepted in 2020 by SHA-256 of
their ten-digit CIK. Take the first 500. Use their 2020 names. This
historical sample inherits the base's selection of companies that have
been in the Russell 1000. It is not a point-in-time index membership list.

Keep 20 UTC calendar quarters per issuer from 2021 through 2025, even
after a company stops filing. Of 8,966 reports, use the newest 10-K
or 10-Q accepted each quarter, breaking ties by SEC URL. A later filing
in the quarter can supersede an earlier disclosure. Use the signal only
after the cutoff day. The period end may be much earlier.

## Reproduce

Install Stated with the `published` extra. Preparation downloads about
2.4 billion characters of text. Use a new folder. The two run commands
invoke Claude Code with Haiku 5.5 and can incur charges. Resume interrupted
readings with the same command. Each trial has separate usage and call logs.

```bash
work=$(mktemp -d)
study=docs/examples/inventory/panel.py
curl -fL https://data.statedlabs.com/index.parquet -o "$work/index.parquet"
python "$study" prepare "$work" --index "$work/index.parquet"
python "$study" run "$work"
python "$study" export "$work"
python "$study" run "$work" --repeat
python "$study" export "$work" --repeat
```

Compare `main/panel.csv` and `repeat/panel.csv` by CIK and cutoff.
The repeat uses the first 50 companies in a separate database.
The screen finds explicit destocking language or an inventory term
near a buyer and a change word. It merges nearby windows and supplies
up to 30 passages in filing order. Only selected filings enter the
reading databases. The CSV combines the full screen with these readings.
Citations identify half-open UTF-8 byte ranges in the original Markdown
at `https://data.statedlabs.com/edgar/data/{filing}.md`.

| Status | Indicator | Meaning |
| --- | --- | --- |
| headwind | 1 | Reported downstream inventory drag |
| other | 0 | Model identified a different meaning |
| no_match | 0 | Screen found no candidate in the report |
| uncertain | blank | Model could not resolve the evidence |
| no_report | blank | No report of either form in this quarter |
| pending or unavailable | blank | Incomplete reading or retrieval |

Zero means no qualifying disclosure found. It cannot establish the
absence of economic pressure. No value carries across quarters.
