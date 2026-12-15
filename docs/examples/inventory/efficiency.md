# Reducing the cost of reading filings

Cheaper reranking and a compact reader cut the projected cost per feature
from $204 to $92. They found 97 of 106 reference positives against 95 for
the original. They also gave 12 fewer definite readings in 480 observations.
Nine of those 12 came from the demand feature. Asking for shorter explanations
and low effort together saved another $3.

## Matched comparison

We reused [the five-feature retrieval study](retrieval.md), including all its
cutoffs, user prompts, questions and cached sources. The original run used Cohere
Rerank 4 Pro and the standard tool-free Claude Code reader. All readings used
Claude Haiku 5.5. We evaluated three changes in sequence.

1. **Compact** kept the user prompt and passages byte-for-byte. Claude Code
   received a short system prompt specific to extracting values, with external
   MCP servers and slash commands disabled. See `CompactReader` in [efficiency.py](efficiency.py).
2. **Fast** changed the reranker to Cohere Rerank 5 Fast. It kept the compact
   reader and original hybrid shortlist of up to 64 chunks. The candidates,
   contextual headers, RSE settings and maximum 16 chunks stayed fixed.
3. **Brief** used the Fast passages unchanged and asked for low effort and
   explanations of at most 15 words together. This exploratory check was
   added after seeing the compact reader costs.

We also repeated the standard reader on the same evidence for the 264 clear
review cases. We counted fresh answers separately when the reader changed
and reused 185 identical inputs, including skips, between Compact and Fast.

## What changed in the answers?

| Method | Mark shown / 106 | Yes / 106 | Yes and mark cited / 106 | Yes on other / 158 | Agreed / 264 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 83 | 95 | 62 | 9 | 139 |
| Repeat | 83 | 96 | 61 | 12 | 141 |
| Compact | 83 | 95 | 63 | 9 | 140 |
| Fast | 84 | 97 | 63 | 7 | 144 |
| Brief | 84 | 99 | 61 | 8 | 141 |

These are counts against previously selected AI judgments. A skip or abstention
earns no agreement. Other means a clear alternative meaning. A positive answer
on such a filing can reflect new evidence. We checked source bytes and
citations. The reviews do not establish population accuracy or validate every
answer. The study covers one cutoff at a time, excluding expiry and persistence.

| Change | Decisions changed / 264 | Agreements gained | Lost | Positives gained | Lost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original to Repeat | 30 | 12 | 10 | 1 | 0 |
| Original to Compact | 22 | 10 | 9 | 1 | 1 |
| Compact to Fast | 23 | 12 | 8 | 3 | 1 |
| Fast to Brief | 27 | 10 | 13 | 2 | 0 |
| Original to Fast | 31 | 16 | 11 | 4 | 2 |
| Original to Brief | 39 | 17 | 15 | 5 | 1 |

Repeating the original reader changed 30 answers. The differences in totals
are too small to establish a quality improvement. Excluding the calibration
quarter, the five runs identified the following counts out of 96 positives.
Original 87, Repeat 88, Compact 88, Fast 90, Brief 91.

| Positives | Cases | Original | Repeat | Compact | Fast | Brief |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Destocking | 15 | 13 | 14 | 13 | 14 | 15 |
| Delays | 10 | 6 | 6 | 7 | 8 | 8 |
| Pricing | 31 | 28 | 28 | 28 | 29 | 29 |
| Labor | 20 | 20 | 20 | 20 | 19 | 19 |
| Demand | 30 | 28 | 28 | 27 | 27 | 28 |

One miss illustrates why the final passages matter. Both rerankers put
[Fortune Brands’ labor inflation disclosure](https://www.sec.gov/Archives/edgar/data/1519751/000156459021039114/fbhs-10q_20210630.htm)
first among the hybrid candidates. Only the original segment selection
included it. Both readers given the Fast passages abstained.

## Cost per feature

The cost sample contains 480 observations, each of five features applied to
the same 96 filings. Prices below scale the recorded search charges and Claude
Code estimates to 40,000 eligible observations on an existing index. Skips
count. The projection assumes one filing per ticker and quarter for 1,000
tickers over ten years. It excludes index building and the calibration below.

| Method | Sent / 480 | Definite / 480 | Search | Reader | Total | Per 1,000 definite | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 465 | 214 | $106.71 | $97.74 | $204.45 | $11.46 | 6.72 |
| Compact | 465 | 199 | $106.71 | $74.86 | $181.57 | $10.95 | 6.03 |
| Fast | 475 | 202 | $15.64 | $76.45 | $92.09 | $5.47 | 5.65 |
| Brief | 475 | 205 | $15.64 | $73.37 | $89.01 | $5.21 | 4.91 |

Definite means yes or other. Original search costs include a shared request
for the union of dense and hybrid candidates. Fast only paid to rerank the
hybrid shortlist. We include each run’s full reader charge with retries.
Input includes cache creation and reads. Times sum search and reading
duration divided by 480 before parallelism. Other work ran on the same machine.

| Mean tokens per observation | Passages | All input | Output |
| --- | ---: | ---: | ---: |
| Original | 2,055 | 7,533 | 1,021 |
| Compact | 2,055 | 4,440 | 863 |
| Fast | 2,104 | 4,531 | 877 |
| Brief | 2,104 | 4,542 | 718 |

Brief still spends $73 on reading alone. It sent 475 of 480 observations
to Haiku. None of the three new configurations used cached input reads on
the cost sample. Passage counts use the [earlier tokenizer](retrieval.md).
All input and output counts come from Claude Code and include retries.

## Can we skip low-scoring filings?

In a separate offline check, we took the lowest top Fast score among the
seven reference positives it identified in the calibration quarter
(0.15844028, before conversion). We simulated skipping the reader below
that score, still charging for search. On the 455 later cost observations,
this cut readings from 450 to 300, projected cost from $92.09 to $67.78
and definite answers from 195 to 153. On the 96 later reference positives,
identifications fell from 90 to 85. All five losses were pricing disclosures.
The threshold uses labels here only. A common cutoff risks disproportionately
excluding evidence for particular features.

## Comparing reranker scores

Relevant Segment Extraction (RSE) uses absolute scores as well as order.
We mapped new scores to quantiles of the original scores for the same
hybrid candidates, pooling 52 filing-question pairs at the earliest cutoff
on March 31, 2021. The mapping averages ties, interpolates linearly and clips
scores outside the observed range. No labels or answers enter the mapping.
The original scores for those pairs cost about $0.14 and were already
available. After conversion we used the same beta transform and [upstream RSE](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/rse.py).
This calibration is specific to the original candidate distribution.

We also tested [MS MARCO MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/233902d25c440f23af6f7d6e94d2946bac0bee0a/onnx)
with the ARM64 quantized ONNX model, four CPU threads, batches of eight
and a 512-token limit. Local reranking averaged 1.28 seconds per cost
observation. Its segments showed 67 of the 106 marks against 83 with Pro
and 84 with Fast. After the calibration quarter these counts were 64, 78
and 78 out of 96. We set a limit of ten fewer marks than Pro for proceeding
to paid readings. The local model missed that threshold. We did not test
its answer accuracy.

## Offline verification

From the example directory run `python efficiency.py SAMPLE readings.jsonl`
against the [frozen sample](README.md#sample). Each record follows
[the retrieval export](retrieval.md#score-another-run) with method keys
`original`, `compact`, `fast`, `brief` and, for clear cases only, `repeat`.
Include `input_tokens` and `output_tokens` per method summed over all attempts.
The scorer checks source hashes, cutoffs, pairings, fixed evidence, shared
decisions and citation locations. It trusts the reported usage and prompts.
The two reader classes are experimental adapters. Stated's defaults are unchanged.

## Scheduled pilot

We ran the same five features through the scheduler on 48 filings absent
from the search study. We sampled 24 issuers with reports in both of the
first two quarters of 2025 from the frozen panel. Each run used a fresh
database, default 2,000-character local passage indexing, a three-month
publication window and one question per feature. Filing mode uses the
document title and section headings available at the cutoff. It maps dense
hits onto 800-character chunks. Its compact score transform uses 41 evenly
spaced ranks from the calibration above. On the earlier 872 stored rankings
the production selector matched 863 passage selections and covered 84 of
106 marked disclosures.

All 240 scheduled values were written in each run. The existing single
reader made 240 requests, gave 77 definite answers and cost an estimated
$275 per 40,000 observations. [Filing mode](../../cli.md#read-one-filing)
made 238 requests, gave 74 definite answers and cost about $87 including
reranking. Both estimates exclude indexing and query embedding charges.
The earlier $204 comparison used a different experimental baseline.
All 276 filing-mode citations matched the correct source bytes.

A second filing run changed 31 of 240 decisions. Twenty-six changes were
between other and unknown. Five involved a positive. The repeat benefited
from cached inputs and is excluded from the cost estimate. The two modes
disagreed on 36 cases. A separate Haiku reading of the pooled cited passages
without previous answers covered those disagreements and all cases where
both modes answered yes. It supported 31 of 43 single positives and 31 of
40 filing positives. These selective checks use the same model and cannot
establish accuracy or quality equivalence.
