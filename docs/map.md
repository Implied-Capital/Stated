# The map: relationships and features whose value is a set

Open **Map** in `stated ui` to read the relationships in the [base](base-layer.md) alongside your own. Run `stated pull` in an older folder to get the published readings. Use `stated demo` for a small offline example.

With the search box empty, choose a filing under **Explore a filing**. Each shortcut opens the company on the date shown. Only examples in your folder dated on or before **As of** appear. **Back to examples** returns to the date you started from.

Search by company name, CIK or ticker. Tickers are labels on the latest visible filing carrying them. They can be missing or shared by multiple companies. Match the issuer by CIK. Follow a counterparty to see the reverse relationship at the same cutoff. Expand a claim to see its passage, publication time and original link where available. A catalog may have only the saved quotation. Browsing does not fetch the full document. Full feature history opens Features across all dates.

The selected date limits the evidence shown. A reading can be older than that date, and a missing relationship does not establish its absence. In the demo the last cited status for Qorvo is June 12, 2026. The example omits the homepage's 75/25 business split. The stored risk run and published business mix give different allocations, and the filing describes products without disclosing that breakdown.

**Source excerpts** shows short passages independently of feature readings. In the demo, open Products to read Item 1 of the November 7, 2025 annual report. A loader can include a passage as a local Source of up to 4,096 UTF-8 bytes with an `excerpt_title` attribute and an `about` link to the company. The view shows the latest 20 eligible passages. Both the Source and its link must be visible at the cutoff.

### Read the company view

**Revenue classified** is the share covered by the business mix estimates.
The share can be less than 100%. Expand **Evidence and reading** for the
original member key, explanation and quoted text. A company's product
description alone does not establish a revenue split.

**Customers disclosed** counts standing customer relationships. Open a row
to check sales channels and the fiscal period. An anonymous customer can
have a share without an identity link. **Pending acquisitions** counts
standing proposals. Terms are per eligible target share in either direction.
Missing amounts stay unknown. Check the cited agreement for exceptions,
withholding and other qualifications.

## Try the two disclosure definitions

The offline demo holds three curated readings for one issuer, each with a verified passage. It has no ongoing feed. If you have an older demo, use `stated demo --folder ~/Stated-demo-2` to keep both versions.

| Feature | Schedule for new runs | Skyworks evidence |
| --- | --- | --- |
| `customer_concentration` | Quarterly | One customer in the selected annual passage. Apple accounts for 67% of FY2025 net revenue including direct sales, distributors and contract manufacturers. |
| `proposed_acquisitions` | Weekdays | One target. The October 28, 2025 announcement and terms cover Qorvo. The June 12, 2026 8-K still calls it proposed. |

The demo replays those dates only. Its unfilled schedule dates have no checks. To use the same instructions for your own subjects, start with a writable research folder containing companies and filings and neither feature key. Run this once in that folder, adjusting the start dates to your coverage window.

```python
from stated import RecordStore
from stated.demo import define_disclosure

with RecordStore("research.sqlite") as db:
    define_disclosure(db, "customer_concentration", start="2025-12-31", author_id="analyst")
    define_disclosure(db, "proposed_acquisitions", start="2025-12-31", author_id="analyst")
```

Use a [full feature session](features.md) so the agent can read several filings, match each counterparty and follow changes. For example, set `company` to a subject ID and run the following with your signed-in harness. The session uses your account and may incur charges.

```bash
stated --db research.sqlite run-features customer_concentration proposed_acquisitions --subject "$company" --to 2025-12-31 --harness codex
```

The count is the number of standing members. A missing reading leaves the date pending. A first reading with no disclosure gives an unknown count. Explicit absence gives zero. A customer with a reported share of zero still counts. An anonymous customer has no link to an inferred company. A proposed deal stands until the evidence supports closing or termination. Check the cited text yourself. These are instructions for the reader, and automatic citation checks cannot establish that the reader understood the filing.

### Replay a checked reading

The [demo loader](../stated/demo.py) uses `stated.disclosures.record_disclosure` for a systematic replay. Call it in date order from a feature run with a store opened at its cutoff. The example below assumes a customer identified by `buyer_id`, a disclosure document and an exact passage. Use the full record IDs.

```python
from stated.disclosures import record_disclosure

with RecordStore("research.sqlite", as_of=cutoff) as db:
    record_disclosure(db, "customer_concentration", subject_id, author_id="annual-run",
                      text="Annual concentration disclosure.", changes=[{
                          "other_id": buyer_id, "text": summary,
                          "citations": [{"source_id": filing_id, "quote": passage}],
                          "attributes": {"named": True, "period": fiscal_year, "value": share}
                      }])
```

Give every changed member a complete reading, including its qualifiers. For an unnamed customer use a disclosure-specific `label` instead of `other_id` and set `named` to false. Use `changes=[]` with `unknown=True` for a first unknown reading. A count of zero requires evidence, supplied as `citations` on the call when there are no member changes.

For `proposed_acquisitions`, give `announced`, `status` (`proposed`), and the disclosed terms in `cash_per_share`, `currency` and `shares_per_share`. A change to `closed` or `terminated` needs a matching proposal, a `resolved` date by the cutoff and a separate source published on or after that date. Verify that its passage confirms resolution. Omitted members keep their prior readings. The helper writes all changes and the new count together, linking each member to its own previous version. Read both directions with `relationships` and inspect ended versions with `members`.

## Check the fixed sample

From the checkout, run `python -m unittest discover -s tests -p 'test_map_sample.py' -v`. The [sample](../tests/test_map_sample.py) uses a new database and blocks network access. Both cases took under a second together on macOS with Python 3.13. They made zero model calls and cost $0 to replay. The release check fails on an unexpected party, an extra or missing standing relationship, a broken reverse link or a changed excerpt.

| Sample | Eligible issuers | Attempted readings | Readings stored | Standing parties | Unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Skyworks filings | 1 | 3 | 3 | 2 | 0 |
| Synthetic annual report | 1 | 1 | 1 | 4 | 2 |

The real readings cover one customer disclosure and two observations of the same acquisition. The counterparty CIK matched all three times, once for Apple and twice for Qorvo. All six citations matched the four distinct passages pinned by accession, original UTF-8 byte range and quote hash. On July 9, 2026 the customer reading was 244 days old and the latest deal status was 27 days old.

The synthetic case exercises six searches. A ticker first belongs to one issuer, disappears and returns under a different CIK. A search for a former name finds the current company through an existing alias. Two similar names remain separate. Aliases describe the visible Entity's current contents. They cannot tell you when the name changed. Of four customers, one links to a known issuer, one to a cited private company, one is anonymous and one has an ambiguous name. Both unresolved parties stay unlinked. All four source spans match.

Across these cases the checks found no missing passages, duplicate companies or false merges. The sample supplies identities and readings. It measures storage, lookup and display of that selection. It cannot estimate extraction error, model cost or coverage of other issuers.

### Additional disclosure sample

The base includes the nine readings below alongside Skyworks. Upgrade Stated and
run `stated pull` in an existing research folder. In **Map**, open Microsoft
on January 18, 2022 and follow the proposed Activision Blizzard acquisition
to the filing. Set the date to October 13, 2023 to see it leave the pending
list. The offline demo contains just the Skyworks selection.

Run `python -m unittest discover -s tests -p test_disclosure_sample.py -v` offline.
To check the nine pinned spans and filing identities separately against a
compatible full database or catalog, run
`python tests/test_disclosure_sample.py /path/to/research.sqlite` from an
installed checkout. A catalog can fetch up to nine public documents from
the configured base service. No harness or model key is needed.

The [sample](../tests/disclosure_sample.json) pins an accession, source ID,
public timestamp, original link, half-open Markdown byte range and excerpt
hash for each reading. Replay uses only the excerpts. The following counts
are for deliberately selected cases, with one reading per filing.

| Case | Eligible issuers | Attempted | Stored | Disclosed parties | Without identity link |
| --- | ---: | ---: | ---: | ---: | ---: |
| Annual sales concentration | 3 | 3 | 3 | 4 | 3 |
| Announcements and outcomes | 3 | 6 | 6 | 3 | 1 |

Cirrus Logic's end customer Apple bought through contract manufacturers.
The share is approximate. Two direct customers of NVIDIA and one Broadcom
distributor remain anonymous. The annual observations were 203, 288 and
357 days old, respectively, on December 10, 2026.

Microsoft–Activision and Chevron–Hess cover cash and stock terms through
closing. Adobe–Figma covers termination. The latter uses a disclosure label
without inferring a security or per-share terms. The December 17 termination
is visible from the December 18 filing. All three proposals have ended by the
last cutoff. Their outcome filings were 1,154, 510 and 1,088 days old.

All nine catalog spans matched. Offline replay found no missing quotes,
duplicate entities, false merges or changed expected terms. It took under
one second with Python 3.13 on macOS, with zero model calls and $0 in model
fees. These are supplied readings and selected identities. Extraction error
and the cost of finding these disclosures with an agent remain unmeasured.

## How relationships are stored

A feature writes one value per subject and date. A set also has members, each a dated Variable with its own quantity, citations and links to the parties.

A relationship is written like any Variable, in one `stated contribute` at a cutoff:

```json
{"author_id": "agent",
 "records": [{"ref": "r", "kind": "Variable", "text": "Borealis Motors is named as a customer, at 31% of revenue.",
   "attributes": {"set": "DEFINITION_ID", "kind": "customer", "key": "customer:BUYER_ID",
                  "value": 0.31, "units": "share of revenue"},
   "citations": [{"source_id": "SOURCE_ID", "quote": "Borealis Motors accounted for 31% of net sales"}]}],
 "links": [{"from_id": "r", "to_id": "SUBJECT_ID", "relation": "about"},
           {"from_id": "r", "to_id": "BUYER_ID", "relation": "with"}]}
```

A later `stated patch` of its `value` writes a new version, and a patch with `"retired": true` ends it.

## A relationship is a Variable

A relationship is stored as a Variable, the record that already carries a value, its units, its citations and its versions.

| Part of a relationship | Where it is held |
| --- | --- |
| The company it is read from | The Variable is linked `about` that Entity, its subject. |
| The other end, when it is a record | The Variable is linked `with` that Entity: the customer, the holder, the target. |
| The other end, when it is a name on a closed list | The attribute `member`: a business line, a region. |
| Its kind | The attribute `kind`, said from the subject's side: `customer` means the other end is a customer of the subject. |
| A quantity, where the source states one | `value` and `units`, as on any Variable. Null when the source names the relationship and gives no figure. |
| The passage it rests on | Its citations: a quote checked against the stored text, with its place in the document. |
| The definition it was written under | The attribute `set`: the feature definition's ID. |
| When it became known | The cutoff it was written at, which is its date. The cited document's own `published` time says when it became public. |
| A change | A new version linked `updates` the one before, which keeps its value and its date. |
| Its end | A new version with `retired: true`, dated by the cutoff at which a run found it ended. |

The other end is linked `with`, not `about`. Everything that reads feature values takes the one Entity a Variable is `about` as its subject, so a customer linked `about` would be listed as a subject with a value of its own. `with` is a new relation name and needs no change to the schema: a link's relation is free text.

A relationship's identity is its `key`: the kind and the other end, as `customer:ENTITY_ID` or `business_mix:power generation`. A member on a closed list takes its feature's key as its kind, so it has one key however a session words it. The relationships that stand for a subject as of a date are the latest version of each key written by that date, leaving out those whose latest version is retired. That is the rule a driver model's Variables are already read by, and the same code reads both.

**The other end is an Entity that exists by then.** A company in the base is found by its CIK. A party the base does not hold, such as a private customer, is an Entity the run creates, which is seen from the run's cutoff. Matching a name in a document to an Entity is the agent's work, never a pattern over text, and a relationship feature is not ready until its matching has been measured: how often two names for one party became two Entities, and how often two parties became one. `stated merge` folds a duplicate into the record kept.

## A feature whose value is a set

Every relationship is written by a feature run, so each has a definition, a schedule and a cutoff. The feature keeps one value for a subject and a date, as today. That value is the set's head, and the relationships are its members.

| Set | Definition | The head's value | A member |
| --- | --- | --- | --- |
| Shares over a closed list, such as revenue by business line | Type `number` from 0 to 1, with `categories` naming the list. A number with categories means one value for each. | The share the members cover together, such as 0.97. Null when the company does not disclose the split. | `member` is one of the categories, `kind` the feature's key and `value` its share. |
| Named parties, such as customers named in the annual report | Type `count`. | How many members stand. | Linked `with` the party, and a `value` only where the source gives one. |

Keeping the head as the feature's one value means nothing else changes. A date is pending until the head has a value or a check. A session that finds nothing changed confirms the head, and every member stands. A session that finds a change writes a new head and, in the same commit, new versions of the members that changed and retirements of those that ended. The feature table shows the head as a column, and the app's Features view opens it to its members.

A session writes members with the calls it already uses for a value, the members first or in one commit with the head. What Stated checks when the head is written or patched, and when a member is:

- a member's `member` is one of the definition's categories, and its `value` fits the definition's type and bounds;
- no two standing members of one subject share a key;
- the head of a shares feature equals the sum of the members standing at its date, within 0.005, so it stays within the definition's bounds as they do; a null head has no standing members;
- the head of a count feature that has members equals how many stand.

**One thing is not checked.** A count feature has no mark saying its value is a set, so a session that writes a count of 3 and no members is accepted, as a plain count would be. The instructions tell the session to write each party, and a review lists heads with fewer members than their count. Closing this in the store takes one column on the definition, which is a change of format: it should ride with the next change the base needs for another reason, not be the reason for one.

## Reading the map

| Read | Returns |
| --- | --- |
| `stated relationships ENTITY_ID [--kind KIND]` | The relationships standing for a company as of the session's cutoff, from both ends: those it is the subject of, and those linked `with` it. Each with its kind, the other end, its value, the date of the version that stands and the passage. |
| `stated members FEATURE [--entity ID] [--from DATE] [--to DATE] --out FILE.csv` | One row for each subject, member and date a member was written, changed or ended: the subject and its CIK, the member's name or the other Entity with its CIK, the value and units, and `ended`, which is true on the row that retired it. This is the table a factor or a risk model reads. |

Both apply the cutoff as every read does. A relationship that has since ended is still found at any date before the run that retired it, with the value it had then.

## Where the map lives

Published relationships belong to the same read-only base as the companies and documents they cite. Your own feature runs write to your workspace. Map reads both at the selected date.

## A single reading

A feature run opens a full agent session for each subject and date. A standing field read once a year for a thousand companies needs a reading that costs cents. `stated run-features --reading single` is a second way to run an agentic feature, chosen when it is run and not part of its definition.

For a scalar feature comparing two documents, [`--reading pair`](cli.md#compare-the-two-newest-documents) gives the model excerpts from the two newest matching Sources in one request. A non-null comparison requires citations to both.

- **What the model sees.** One request with every tool off, for each feature due: the definition, and an excerpt of the subject's newest document that the run counts (`--form`, `--item`) and the cutoff sees. The excerpt is the passages a search of that document returns, in the document's order, or the whole document when it is short. The run names the questions to search for with `--ask`, each bringing its share of 30 passages and at least ten by default. With no questions the search uses the first paragraph of the instructions. [`--passages N`](cli.md#limit-the-passages-in-a-single-reading) sets a total shared across the questions, even when this gives each fewer than ten.
- **What it is told of the last reading.** For a set, the members that stand and their values, with the instruction to take every value from the excerpt and to keep a business under the member that already covers it unless the excerpt shows the business changed or the member does not fit. Without this, one business is put under one member this year and another the next.
- **What it answers.** For a single value the model returns JSON with `value`, `period`, an explanation in `text`, the supporting `passages` by number and `expires` when the reading would lapse. Even a null value can cite evidence, such as a plan that explicitly assigns no weights. If the excerpt simply lacks evidence, the model should explain the gap. A set over a closed list still gives each member with its value and its quote.
- **Checking the evidence.** Stated resolves the selected passage numbers against the original excerpt and verifies the bytes in the source before writing. It rejects missing values, out-of-range numbers and non-null values without evidence. A different period gets a new dated value even when the number stays the same. For readings with a period or expiry, a new supporting passage also gets its own value. A confirmation can carry a new expiry. A checked passage can still be misinterpreted.
- **What Stated writes.** The value, or the members and their head, with each quote as a citation. For sets and older harnesses that return a single quote, the quote is found in the excerpt the reading was shown, with runs of white space, dashes and quote marks compared loosely, and the citation carries the document's own characters at that place. An answer that is not the shape asked for, names a member off the list, or carries a quote that is not in the excerpt is sent back once with the reason; if the second answer cannot be written either, nothing is written and the date stays pending. Two entries for one member add. Members that add up to no more than 0.02 over the definition's maximum, as a report's rounded figures can, are scaled back to it. An entry with a value of zero is left out, and a member that returns after it was retired updates that retirement. A date with no counted document to read gets an unknown value and no request. A member that no longer appears is retired; one within the tolerance of its standing value is left as it is; a reading that changes nothing confirms the latest value.
- **What it cannot do.** It reads one document, so it cannot reconcile reports or follow a relationship, and it reads only what the search returns. A set of named parties needs a session, which can find the other end's Entity.

In a first trial on five companies at two dates, single readings named the same largest line as sessions every time, and differed most where a session had split a segment the excerpt did not break out. A second trial read 200 companies' annual reports: as first built it wrote 128, most of the rest refused because a quote occurred more than once in the report. With quotes found in the excerpt and three questions choosing it, 198 of the 200 dates were done, seven of them with no member the excerpt supported. A reading can still cover only part of revenue; nothing checks that shares add to one, since not every set's do.

## Order of work

1. Relationships: the `with` link, the member attributes and their checks, and `stated relationships`.
2. Sets: categories on a number feature, the head's checks, `stated members`, and the Features view opening a head to its members.
3. The first relationship feature, business mix over a closed list of lines, run by sessions for a few companies, with its matching and its agreement between two runs measured.
4. The single reading (built), then the same feature across the base's companies as part of the base.

### Acquisition filings

Run `stated pull`, then open **Map** and search for Activision Blizzard
as of January 20, 2022. Open **Acquisition filings** to see the target's
report of its sale to Microsoft. Change the date to January 17 to check
that the announcement is still hidden. **Features** lists each filer's
history, including reports where the reader found no event. When an announcement
and a follow-up use the same passage, terms and availability time, Map shows
a single entry. The feature retains both readings.

The [selection rules](../stated/risk/acquisition_candidates.py) use filing
metadata. The reader checks the actual 8-Ks and exhibits for events and terms.

* **Announcements.** A company files a 425, DEFA14A, SC TO-C, SC14D9C,
  SC TO-T, SC 14D9, PREM14A, DEFM14A, PREM14C, DEFM14C or SC 13E3.
  The same filer must report 8-K item 1.01, 7.01 or 8.01 on that Eastern
  calendar day, the day before or the day after. Allow five days on either
  side of the company's membership span. Wait for the next day of filings
  before finalizing the match.
* **Repeat filings.** Skip a match if the filer had a match in the previous
  20 days, or a strong match in the previous 120 days. A match is strong
  when it includes a form other than DEFA14A or an 8-K with item 1.01.
  Even skipped matches restart the relevant clocks.
* **Follow-ups.** Once a target reports a signed deal, read later 8-Ks
  under items 1.01 and 1.02 for amendments, replacements and terminations.
  Skip days already read as announcements. The risk model counts from
  the first trading close after disclosure, for up to 500 trading days.
  A reported resolution ends the window. A new buyer can start another.

The historical run used the risk model's membership and trading panel.
Daily updates use the base publisher's monthly Russell 1000 membership
and NYSE trading days. The last known membership continues until the next
snapshot. The daily reader has no security price filter. These differences
can affect coverage. The base also retains 39 reports selected by merger
language from December 1–11, 2026. Their reader is `haiku/acquisition-1`.
A closing disclosed only under item 2.01 can escape the form screen.

`acquisition_filings` records what a company reported about an acquisition in
selected 8-Ks and exhibits. Both buyers and targets file reports. An
agreement, offer, change of terms, termination or completion is an event.
`none` means the reader found no such event in these passages. It says
nothing about whether a previous deal is still open. Use
`proposed_acquisitions` for the separately maintained count of a buyer's
pending targets.

Each company has one category value for each day read, dated to the latest
input used. New announcement readings include the selecting form, its SEC
accession and acceptance time under `trigger`. If the form arrived after
the 8-K, its time controls availability. Historical imports retain the
latest cited report time. Open a Variable's `events` attribute for every reading,
including those grouped under `multiple` when the categories differ.
Each reading gives the filing identifiers, reader, first publication time,
availability time (`accepted`), and indexes into the Variable's citations.
The parties and terms are interpretations of the text. A filing can report
a total price without stating per-share terms. Those fields stay null.
A closing estimate is never a resolution.

The [base builder](../stated/acquisition_filings.py) accepts checked readings
in a disposable catalog. It verifies the primary or joint filer, resolves
terms and timing quotes to the original UTF-8 byte ranges, checks quoted
numbers, and cites the latest input. Where the reader supplied no terms
sentence it includes filing context. A repeated or out-of-order day for
a company stops publication. The builder tests the sealed update against
that catalog before returning its checksum.
