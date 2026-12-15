# Did the reader receive the table rows it needed?

Score a whole context at a token budget. An answer model is unnecessary for this check.
[Relevant Segment Extraction](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/rse.py)
selects variable-length segments, sometimes crossing pages. The scorer unions the source
bytes actually delivered for each page. One long segment and several pieces that cover
the same text get the same credit. Repetition still costs tokens.

[financebench.csv](financebench.csv) covers all 23 `metrics-generated` questions with
multiple evidence entries in the [public FinanceBench sample](https://github.com/patronus-ai/financebench/tree/cc39aeb4afdf33909ee1412188bf89035950c2eb).
For each, we marked one set of statement rows in the referenced PDFs. `headers` locate
the units and periods and `inputs` locate the labeled calculation rows. For example,
Amazon's payable days need cost of sales, inventories and accounts payable across
two statements. These are our annotations. FinanceBench provides the reference pages.

* **Complete** requires every marked span across both pages. A gap inside a row fails.
* **All pages** only requires touching both pages. It can pass even with no usable rows.
* Equivalent disclosures elsewhere and partial rows containing just the requested years
  can suffice for an answer and still miss these targets. A complete context can also
  contain distracting or conflicting information. Check answer accuracy separately.

## Run on a set of retrieved contexts

1. Use the pinned PDFs. Extract each with Poppler 25.12.0
   `pdftotext -layout -enc UTF-8 report.pdf -`. Split on form feeds before calling
   `page_bytes` on each page. Keep page numbers one-based and use the filename stem
   as the document ID. Each annotation is a half-open UTF-8 byte range on that page.
2. Run search without revealing the targets, gold document IDs or answers. For each budget
   pack the actual reader input first. Record the total token count including labels,
   separators and repeats using one tokenizer across methods. Record only delivered
   source spans, splitting cross-page segments at page boundaries. Exclude generated
   headers from span credit. The scorer trusts your reported tokens and offsets.
3. Write one JSON line per question, including empty results. Each span is
   `[document, pdf_page, sha256_of_page_bytes, start, end]`. The scorer checks the
   page digest and bounds when a returned page matches an annotated location.

From this directory, an adapter producing one record could use the following code.

```python
import json
from evidence import page_bytes, span

def export(question_id, tokens, excerpts):
    spans = [span(doc, page, page_bytes(text), a, b) for doc, page, text, a, b in excerpts]
    return json.dumps(dict(question_id=question_id, tokens=tokens, spans=spans))
```

Run `python evidence.py contexts.jsonl --budget 6000`. The output includes the
missing ranges for each question. Use a separate file per method and budget.

## Pilot on the public sample

We searched all 84 referenced PDFs together. The experiment used 59,659 page-local
chunks of up to 800 characters, with document, page and page-opening text for search.
We used 512-dimensional OpenAI text-embedding-3-small vectors quantized to signed bytes.
Dense search took the top 200 per query. Hybrid combined dense and Porter FTS5 BM25
ranks by reciprocal rank fusion (60), keeping 200. Cohere Rerank 4 Pro scored their union
once per query. Each method kept its own candidates and applied the dsRAG Cohere
score transform and upstream balanced RSE. Claude Haiku 5.5 generated up to six queries
using the [dsRAG evaluation guidance](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/eval/financebench/dsrag_financebench_eval.py).

We visited segments in returned order, skipping any that no longer fit intact. Costs
include source labels and delimiters using cl100k_base. Each cell counts questions with
all marked spans out of 23. Full keeps RSE's own limits with no added token cap.

| Query and retrieval method | 2k | 4k | 6k | Full | Mean tokens at 6k |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original question, dense | 9 | 19 | 21 | 21 | 4,816 |
| Generated queries, dense | 3 | 9 | 14 | 21 | 5,753 |
| Generated queries, hybrid | 2 | 8 | 13 | 22 | 5,827 |
| Generated queries, dense, reordered | 7 | 17 | 20 | 21 | 5,657 |

The last row is exploratory. It orders the same whole segments by their highest
chunk score in a separate dense search for the original question, preserving order
on ties and putting segments with no scored chunks last. It recovered six of the
seven losses at 6k. All seven had whole segments containing the marked evidence that
together fit in 3,000 tokens, as checked **after** retrieval using the annotations.

This pilot tests one parsing and packing policy on a small public subset. The
[historical dsRAG result](https://github.com/D-Star-AI/dsRAG#financebench) measures
end-to-end answers with a different configuration. The table measures source coverage.

In a separate answer check, Haiku 5.5 read the 6k generated-query dense contexts.
A fresh Haiku call comparing each response to the public answer accepted seven of
the nine that missed a marked span, and rejected two of the fourteen with full coverage.
For Corning, the context omitted the marked cost-of-sales row. A reader could still
derive the amount from sales less gross margin elsewhere in the filing. Matching the
result also doesn't guarantee that the evidence came from the requested statement.
Treat the automatic grades as a diagnostic. Neither measure certifies correctness.
