# Factors preview

A factor starts with a dated exposure per security. A company can have
more than one listing. Whether its feature explains returns is a separate
statistical question. The cards on the website use invented numbers.

## Measure exposure before the close

Use the [tables example](examples/tables/README.md#select-securities-before-a-close)
to supply trading closes, membership and tradability. For this example use
an installed [map](features.md#build-and-try-a-local-map-release) and put
ten-digit CIKs in the membership file's `issuer_id` column.

```python
from stated.market import decisions
from stated.exposures import ExposureSpec, exposures

universe = decisions(db, calendar=calendar_id, membership=membership_id,
                     tradability=tradability_id)
wireless = ExposureSpec("business_mix", identity="cik",
                        member="semiconductors_wireless")
for row in exposures(db, wireless, universe):
    print(row.decision.close, row.decision.security_id, row.value,
          row.reason, row.reading_date, row.available, row.member_id)
```

Only use a reading dated on or before the session and supported by
evidence available strictly before its close. If a new reading came out
after the close, the previous eligible one still stands. A reading with
unknown availability makes exposure unknown. An explicit null supersedes
a prior observation. Results retain the definition and reading IDs, and
the member ID where present. Open those records to inspect citations.
This operation reads no returns and makes no graph changes.

For example, P&G's published growth of 4% became available at
20:10:33 UTC on October 22, 2026. At a supplied 20:00 UTC close that day
the previous 0% remained eligible. At the October 23 close, 4% was eligible.
These are retrospective readings. A definition designed later can still
reflect hindsight.

## Fix the comparison before testing it

- Use a full feature definition ID to pin the procedure, or a key for its
  current definition. The default maps `issuer_id` to a graph Entity ID.
  To map a security-level feature by a stable listing key use
  `by="security_id", identity="security_id"`. Ambiguous and absent matches
  get separate reasons. Tickers cannot serve as identity keys.
- Numbers and counts use their stored units. Set `scale=100` to express a
  fraction in percentage points. Boolean true gives 1 and false gives 0.
  Multi-period arrays need a scalar definition first.
- For a category use `category="industrial", reference="consumer"`. They
  give 1 and 0. Other classes fall outside that comparison.
- A set requires a member. For a fully allocated business mix an omitted
  line gets zero. Partial coverage leaves it unknown. Skyworks had 80%
  classified on October 27, 2025, with no wireless line. On July 9, 2026
  its published wireless exposure was 1. This is an estimate from the
  feature run. The 10-K does not give that split.
- Keep rows with a missing numeric value for diagnostics. Do not replace
  them with zeros. The output is in fixed units before normalization or
  regression weighting.

## Define the grid constraint example

This creates a real feature procedure. Use a writable research folder.
Only a dated feature run can supply a reading.

```python
grid = db.define_feature(
    key="grid_power_constrained", type="boolean", author_id="analyst",
    instructions=(
        "As of the cutoff, does the company report a current shortage of grid power "
        "or a utility connection delay limiting operations or expansion at a named site? "
        "Give true for a cited current constraint, false for an explicit statement of "
        "adequate supply or resolution covering the relevant sites, and null when "
        "unclear. General risk language, high prices and future demand alone do not "
        "establish a constraint. Cite the site, timing and exact statement."))
db.schedule_feature(grid.id, start="2026-01-01", every="month")
```

Follow the [feature run example](examples/feature-run/) with your own
subjects and harness, then use `ExposureSpec(grid.id, identity="cik")`.
This definition has no published coverage or measured return effect.
