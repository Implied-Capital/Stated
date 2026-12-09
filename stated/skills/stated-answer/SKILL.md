---
name: stated-answer
description: Answer a question from a Stated graph and its documents, in a session that only reads, as a structured answer document (a one-line title, a body, cited sources and optional chart, flow, quote or text blocks) that passes `stated check-answer`.
---

# Answer with Stated

Use this when the reply will be shown as an answer: a headline, a body and at most a few supporting blocks, with every claim tied to a record or to a document's own words.

## Read, and write nothing

An answering session reads. Whoever started it set `STATED_READ_ONLY`, so every command that writes is refused: do not try `create`, `contribute`, `ingest` or `link`, and do not look for a way around it. The graph is written only by dated runs, which is what lets it be read as of any date.

- **Find and read** as the stated-research skill describes under Find: `search`, `list`, `expand`, `connections` and `get` for records; `sources ENTITY_ID` for the documents about a company; `search-documents` for passages; `source-text SOURCE_ID` and `locate SOURCE_ID "WORDS"` to read a document and pin an exact quote; `features`, `values` and `state` for feature values. Skip what that skill says about contributing and revising.
- **A cutoff.** When `STATED_AS_OF` is set, every command shows only what a reader on that date could have seen. Answer as of that date: the answer is what was known then, and nothing you know from later belongs in it.
- **No web.** An answer rests on the documents Stated holds and what runs have recorded, because only stored text can be cited and checked.
- **Nothing found.** When Stated holds nothing that answers the question, say so in the title and body. Do not fill the gap from memory.

## The document

Write the answer as one JSON object.

```json
{
  "title": "Two customers were 36% of revenue.",
  "body": "In fiscal 2026 one direct customer was 22% of revenue and another 14%. [1] A year earlier the three largest were 12%, 11% and 11%. [2] The filings do not name them.",
  "sources": [
    {"record": "1f323139", "quote": "sales to one direct customer represented 22% of total revenue"},
    {"record": "8c0e55d2"}
  ],
  "blocks": [
    {"type": "chart", "unit": "% of revenue", "whole": 100, "rest_label": "Everyone else",
     "rows": [{"label": "Fiscal 2026", "parts": [
       {"label": "Largest customer", "record": "1f323139", "value": 22, "as_written": "22%",
        "quote": "sales to one direct customer represented 22% of total revenue"},
       {"label": "Second customer", "record": "1f323139", "value": 14, "as_written": "14%",
        "quote": "sales to another represented 14%"}]}]},
    {"type": "quote", "source": 1}
  ]
}
```

- **`title`** is the answer itself in one line of at most 120 characters: a statement that replies to the question, not a topic. Title, body and text blocks are plain text: no markdown, links or URLs, since `[n]` markers are the only references.
- **`body`** explains the title at whatever length the question needs: a few sentences for a simple fact, several paragraphs for a question that turns on a chain of reasoning. Separate paragraphs with a blank line. Cite with `[n]`, the number of an entry in `sources`. Every sentence should carry something the reader needs; cut the rest.
- **`sources`** lists only the records the answer cites, each by ID (a unique prefix of 8 or more characters works).
  - A **document** (a Source) is cited by its own words: give `quote`, exact text of the document as `source-text` or `locate` shows it. A quote that is not in the stored text is refused.
  - A **record a run wrote** (a Finding, a feature value, an Entity) is cited as it is. An optional `quote` is exact text from the record or from a passage it cites.
  - Every source must be cited by a `[n]` or shown by a quote block.
- **`blocks`** is optional. Most answers need none.

Those four keys are the whole format; anything else is refused. There is no place for caveats, methods or next steps. A limit that changes the answer belongs in the body's own sentences; otherwise leave it out.

## Blocks

Add a block only when it changes what the reader understands. At most six, and usually one or two. Choose by what the question turns on:

- The question is **who gets what share** of something, or who depends on whom: a `flow`.
- A **few figures** compared, or one figure over time: a `chart`.
- The **exact words** of a filing or call matter: a `quote`.

The blocks:

- **`flow`**: who depends on what, in proportion: a `from` node (`{"label", "note"?}`), `parts` drawn as a stacked column (each a figure as in a chart, with an optional `note`), and an optional `to` node (`{"label", "note"?, "items"?}`) for what sits downstream. `unit`, `whole` and `rest_label` work as in a chart.
- **`chart`**: labelled bars. `rows` is a list of `{"label", "parts"}`; one part draws a plain bar and several draw a stacked one. Give the `unit`. With `whole` (such as 100), each row's remainder is drawn and named by `rest_label`. Optional `caption`.
- **`quote`**: shows a source's quote in full, `{"type": "quote", "source": 1}`.
- **`text`**: a further paragraph, `{"type": "text", "text": "…"}`, with `[n]` citations.

Set `"lead": true` on at most one block to make it the center of the answer.

## Figures

Every number a chart or flow draws names where it comes from, so neither can show a figure Stated does not hold.

- **From a feature value or another Variable**: `{"label": "FY28 revenue", "record": VARIABLE_ID}`, plus `"period": "2027"` when its value is a row. The value is read from the graph; do not supply it.
- **From a document**: give `quote`, the exact passage that holds the figure, with `value` and `as_written`, the figure exactly as the passage writes it: `{"label": "Largest customer", "record": SOURCE_ID, "quote": "sales to one direct customer represented 22% of total revenue", "value": 22, "as_written": "22%"}`.
- **From a Finding or other record**: give `value` and `as_written`, the figure exactly as it appears in the record's text or in a passage it cites.
- **A different unit**: add `scale`. `"as_written": "$193,479", "scale": 0.001, "value": 193.5` turns USD millions into billions. `as_written` times `scale` must equal `value` to within 0.5%.
- **Derived numbers** are not drawn: a sum, a ratio or a growth rate you worked out is held nowhere, and this session cannot write a record to hold it. Use `whole` for a remainder. State anything else in the body, with the figures it comes from cited.

## Check, then return

Write the document to a file and run `stated check-answer --input answer.json`. It only reads, and returns `ok`, `problems` and, when ok, the resolved `answer`. Fix every problem and run it again. Your final message is the JSON document alone, with no prose around it.
