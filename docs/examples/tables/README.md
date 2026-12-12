# Dated tables for a small universe

These seven CSVs are synthetic. They show how to keep issuers, securities and trading sessions separate. They require no data provider, credentials or model calls. Run this example from the checkout after installing Stated. It creates a temporary workspace, reads a supplied calendar and two other releases, then prints seven rows.

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from stated import RecordStore
from stated.market import observations

folder = Path("docs/examples/tables")
with TemporaryDirectory() as tmp, RecordStore(Path(tmp) / "prices.sqlite") as db:
    def load(name, published):
        text = (folder / f"{name}.csv").read_bytes().decode("utf-8")
        return db.ingest_table(description=name, table_text=text, author_id="example",
                               attributes={"published": published}).id

    membership = load("membership", "2026-01-02T21:10:00Z")
    rows = observations(db, calendar=load("calendar", "2025-12-31"),
                        membership=membership,
                        returns=load("returns", "2026-01-06T22:00:00Z"),
                        convention="total_simple_usd")
    for row in rows:
        print(row.date, row.security_id, row.issuer_id, row.return_value, row.return_known)
PY
```

The first two rows belong to the same issuer and different listings. A return of `0` on listing B is an observation. Its blank return on January 5 stays unknown with a row locator. On January 6 listing B has left the universe and listing C lacks a row altogether. Both blank and missing returns give Python `None`. Only the former has a `return_row`. Header rows count as row 1.

## Replace the example inputs

- [calendar.csv](calendar.csv) supplies one date per trading session. Stated never infers trading days from weekdays. Use a calendar known by those dates.
- [membership.csv](membership.csv) assigns each listing to one issuer per interval. Use a stable security identifier across ticker changes. The start is inclusive and the end exclusive. A blank end is open. The example assumes the removal was announced by the release date. Only supply an end when it was known at that release. Use a separate release for later changes.
- [returns.csv](returns.csv) uses simple total returns as fractions in USD, with the date naming the close at the end of the interval. Use a single convention and currency per table. The reader checks the exact convention label and does no conversion. Returns for non-trading dates, inactive listings, duplicate observations and nonfinite values fail.
- [sectors.csv](sectors.csv) supplies issuer-level categories. Use [import-feature](../../features.md#import-a-feature-from-a-table) on a category definition with `identity={"issuer_id":"issuer_id"}`, `period="period"`, `value="sector"` and `published="available"`.
- [exposures.csv](exposures.csv) supplies externally computed size exposures per security. Use a numerical definition, `identity={"security_id":"security_id"}`, `period="date"`, `value="size_z"` and `published="available"`. Create separate Entities with those identity attributes first.

## Interpret dates

The membership and return availability fields take the later of the row and Source timestamps. A date without a time only establishes a day. The reader includes a security from the first session in its interval on or after membership became known. Intraday use still requires comparing the timestamp to your cutoff. The reader aligns one release of each table. Reopen the appropriate release for each cutoff when using multiple vintages.

The return file here is a retrospective release on January 6. Its earlier observations were unavailable from that file before then. Preserve actual release timestamps, including on backfills. For daily return observations use this reader rather than carrying a value forward from a prior session. The output covers data alignment only. It does not estimate factor returns or forecast risk.

## Select securities before a close

Use [closes.csv](closes.csv) for an explicit trading calendar, including early closes.
Give each close a time zone and use its UTC date as the session date. Supply
[tradability.csv](tradability.csv) separately. These synthetic flags are scheduled
in advance. The reader takes the later of each row and its Source release time.

Insert these lines after the print loop inside the same `with` block as the first example.

```python
from stated.market import decisions

rows = decisions(db, calendar=load("closes", "2025-12-31"),
                 membership=membership,
                 tradability=load("tradability", "2025-12-31"))
for row in rows:
    print(row.close, row.security_id, row.excluded)
```

The membership file arrived after the January 2 close, so the first decision
is January 5. A qualifies on both remaining days. B cannot trade on January 5
and leaves the universe on January 6. C has a flag exactly at the first decision
close and no flag at the second. Both give `unknown_tradability`. Only a
`true` flag known strictly before that session's close qualifies. A date
without a time can establish availability from the next day onward. No flag
carries forward, and a later return cannot change the selection.
