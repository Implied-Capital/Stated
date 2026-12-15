# What better search buys a filing feature

Hybrid identified 95 of 106 reference positives, dense identified 94 and lexical
screening identified 74. Hybrid cost 4.4 times as much per observation with
the index already built. It gave 2.1 times as many definite readings on the
random filings. Both search methods sent almost every report to the reader.

The [cost experiment](efficiency.md) tests cheaper reranking and reading
on these same filings and measures how often a repeated reading changes.

## Test

We fixed the [original five definitions](experiment.md), reader instructions and
report at each cutoff. The [calibration split](calibration.md) excludes the
first 50 issuers. Its remaining 8,008 reports supply two samples.

- **Quality.** Use all 397 prior [AI reviews](README.md#blind-review) on those issuers.
  Score 106 positives and 158 clear alternative meanings. The other 133 cases
  are ambiguous or lack evidence. Skips and abstentions earn no agreement.
- **Cost.** Use the first 96 filings in the earlier test hash order for each
  question. These 480 observations include skips. Five overlap the reviewed
  sample. In all, the trial searched 484 filings across 286 issuers for 872
  distinct filing and question pairs.

This is an exploratory comparison. The review oversamples promising disclosures
and covers selected passages. No one independently adjudicated the labels.
A disagreement can uncover new evidence. For example, the pricing reference for
[H&R Block](https://www.sec.gov/Archives/edgar/data/12659/000183886223000011/hrb-20221231.htm)
marked a wage discussion. Both new searches found management crediting an
increase in average charges alongside higher volume for assisted tax revenue growth.

## Methods

* **Lexical** reran the original generated proximity rules and first eight
  windows in source order. All windows matched the previous run.
* **Dense** used the feature question alone to rank each filing's chunks by
  dot product of 512-dimensional signed byte embeddings from OpenAI
  text-embedding-3-small. Keep up to 64.
* **Hybrid** combined the dense ranking with the top 64 SQLite FTS5 Porter
  BM25 matches using reciprocal rank fusion with constant 60. Keep up to 64.

For the latter two, we split the reports into 194,702 source chunks of up to
800 characters. Contextual headers combined company, form, period, a short Haiku
summary from the filing outline and excerpts, and local section titles. Cohere
Rerank 4 Pro scored the union of candidates with these headers once per question
and filing. Each method retained its own candidates. We applied dsRAG's Cohere
score transform and [upstream RSE](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/rse.py)
with balanced settings and an overall limit of 16 chunks to approximate the
lexical text allowance. We kept entire segments, dividing them into numbered
passages of up to 2,000 characters for citation.

Each nonempty context went to a fresh, tool-free Claude Haiku 5.5 reading with
Stated's single-reading prompt and answer parser. We verified citations against
the delivered source bytes. Generated headers stayed outside the reader input.
We shared identical prompts within a pair across methods and reread the lexical
baseline. This tests one cutoff at a time. The benchmark calls the reader
directly and omits the scheduler's instruction about expiry for all three
methods. Expiry dates, persistence and carry-forward are outside the score.

## Results

| Method | Shown / 106 | Identified / 106 | Identified and cited mark / 106 | Yes on other / 158 | Agreed / 264 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical | 64 | 74 | 54 | 6 | 91 |
| Dense | 76 | 94 | 61 | 11 | 135 |
| Hybrid | 83 | 95 | 62 | 9 | 139 |

A marked location counts when the delivered passages cover every byte, even
across adjacent passages. The dense shortlist contained 89 marked positives
and hybrid contained 98. After reranking and RSE these fell to 76 and 83.
Other passages can answer the same question. A citation match requires a yes
and complete coverage of the mark by the cited passages. “Yes on other”
counts positive readings on filings the reviewer labeled as another meaning.

| Positives identified | Cases | Lexical | Dense | Hybrid |
| --- | ---: | ---: | ---: | ---: |
| Destocking | 15 | 9 | 14 | 13 |
| Delays | 10 | 7 | 6 | 6 |
| Pricing | 31 | 22 | 27 | 28 |
| Labor | 20 | 8 | 20 | 20 |
| Demand | 30 | 28 | 27 | 28 |

Hybrid gained 25 positives and lost 4 relative to the fresh lexical readings.
It found 14 positives on reports the screen skipped. Labor accounted for
12 of the 21 net gains. Dense and hybrid differed on nine positives, with
five unique to hybrid and four unique to dense. Repeating the lexical
readings changed two positive-case decisions while the total stayed at 74.
Small differences can reflect reader variation.

## Cost and throughput

Search, reading and total are estimated USD per 1,000 filing-question pairs
on an existing index. Definite means a yes or other reading. Mean context
tokens and seconds include skips. Definite readings can still be wrong.

| Method | Sent / 480 | Definite / 480 | Mean tokens | Search | Reading | Total | Per 1,000 definite | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 259 | 100 | 760 | $0.00 | $1.17 | $1.17 | $5.63 | 2.94 |
| Dense | 466 | 198 | 2106 | $2.67 | $2.46 | $5.13 | $12.44 | 6.67 |
| Hybrid | 465 | 214 | 2055 | $2.67 | $2.44 | $5.11 | $11.46 | 6.72 |

Search charges include the query embedding and full shared reranking bill
for each method in isolation, a conservative estimate when the union required
two billing units. Reader charges use Claude Code's estimates including retries.
Seconds sum search and reading durations per observation before parallelism,
excluding local preparation, index construction and graph writes. Context tokens
use cl100k_base on the delivered passage text, numbering and separators.

The shared index for the 96 reports cost $0.18 for headers and $0.21 for
embeddings. Spread across five features, that adds about $0.81 per thousand
observations. No model charges apply to the local lexical scan.
Across both samples, 16 concurrent reader workers completed 1,895 model
calls in 701 seconds including one retry. The methods shared duplicate
readings, so this is combined throughput. The individual times in the table
charge each method for every reading it would need on its own.

## Score another run

From this directory run `python retrieval.py SAMPLE observations.jsonl` with
the original [filing cache](README.md#sample). The script scores a supplied
export offline. It checks the sample, definitions, baseline windows, source
locations and paired results. It trusts reported costs, durations and model decisions.

Each line contains `topic`, `filing`, `cutoff`, `sha256` of the source, `recipe`
(the SHA-256 of the original topic JSON bytes), and `methods` keyed by
`lexical`, `dense`, `hybrid`. Each method supplies `status` (`yes`, `other`,
`uncertain` or `no_match`), `ranges` and `citations` (lists of half-open UTF-8
byte pairs), `calls`, `context_tokens`, `reader_usd`, `reader_seconds`,
`search_usd` and `search_seconds`. A skip has empty ranges and zero reader usage.
