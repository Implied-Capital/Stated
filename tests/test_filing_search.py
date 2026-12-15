from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from stated import OpenRouterReranker, RecordStore, SourceSegment, extract_segments
from stated.filing_search import FilingSearch, _fuse, _ranges


class FilingSearchTests(unittest.TestCase):
    def test_fast_context_and_calibration(self):
        model = OpenRouterReranker("cohere/rerank-5-fast", api_key="offline")
        with RecordStore(":memory:") as db:
            text = "# Revenue\n" + "€ rose. " * 1800
            doc = db.ingest_source(description="Acme", document_text=text, author_id="a")
            sent = []

            def answer(endpoint, payload):
                sent.extend(payload["documents"])
                return {"results": [{"index": i, "relevance_score": 0.9}
                                    for i in reversed(range(len(sent)))]}

            with patch.object(model, "_post", answer):
                spans = FilingSearch(reranker=model).ranges(db, doc, "Revenue?")
            self.assertTrue(sent[0].startswith("Acme\nRevenue\n\n# Revenue"))
            self.assertTrue(spans)
            for start, end in spans:
                passage = db.read_source_text(doc.id, start_byte=start, end_byte=end)
                self.assertNotIn("Acme", passage)
                self.assertLessEqual(len(passage), 2000)
        scores = [model.transform(x) for x in (0, 0.001, 0.04, 0.05, 0.9, 1)]
        self.assertEqual(scores, sorted(scores))
        self.assertEqual(len(set(scores)), 4)
        self.assertAlmostEqual(model.transform(0.046481), OpenRouterReranker(
            "cohere/rerank-4-pro", api_key="x").transform(0.482039))

    def test_local_fusion_uses_embedding_once_and_keeps_lexical_hits(self):
        self.assertEqual(_fuse([0, 0, 1], [2, 1]), [1, 0, 2])
        embedder = Mock(model="test")
        embedder.embed.return_value = [bytes(512)]
        search = FilingSearch(reranker=Mock(), embedder=embedder)
        search.reranker.score.return_value = [0.0] * 64
        search.reranker.transform.side_effect = float
        with RecordStore(":memory:") as db:
            doc = db.ingest_source(description="Report", document_text="x" * 80000 + " inflation", author_id="a")
            n = db.chunk_source(doc.id, max_chars=800)
            with self.assertRaisesRegex(ValueError, "matching embeddings"):
                search.ranges(db, doc, "inflation")
            db.set_passage_vectors(doc.id, [bytes(512)] * n, model="test")
            for _ in range(2):
                self.assertEqual(search.ranges(db, doc, "inflation"), [])
            self.assertTrue(any("inflation" in p.text for p in search.reranker.score.call_args.args[1]))
            embedder.embed.assert_called_once_with(["inflation"])

    def test_catalog_hits_are_scoped_and_verified(self):
        doc = SimpleNamespace(id="f", text="Report", author_id="a", updated_at="")
        db = Mock(as_of="2024-03-31")
        db.read_source_text.return_value = "a" * 80000
        db.text_held.return_value = (), ("f",)
        scorer = Mock()
        search = FilingSearch(reranker=scorer)
        with patch("stated.hosted.service_address", return_value="service"), patch("stated.hosted.search") as remote:
            for hits in ([], [("other", 0, 1, "a")], [("f", 0, 1, "b")], [("f", 0, 90000, "a")]):
                remote.return_value = hits, (), "embedding"
                with self.assertRaises(ValueError):
                    search.ranges(db, doc, "sales")
            scorer.score.assert_not_called()
            remote.assert_called_with("service", "sales", as_of=db.as_of, filings=("f",), limit=64)
            remote.return_value = [("f", 799, 801, "aa")], (), "embedding"
            scorer.score.return_value = (1, 1)
            scorer.transform.side_effect = float
            self.assertEqual(search.ranges(db, doc, "sales"), [(0, 1600)])

    def test_whole_segments_share_one_chunk_budget(self):
        parts = [SourceSegment("f", i, i + 1, "a") for i in range(45)]
        indices = [*range(8), *range(30, 40)]
        self.assertEqual(_ranges(parts, indices, [1] * len(indices)), [(0, 8), (30, 38)])
        self.assertEqual(_ranges(parts, indices, [1] * len(indices), budget=3), [(0, 3)])
        for bad in (0, -1, True, 1.5):
            with self.assertRaisesRegex(ValueError, "max_total_passages"):
                extract_segments((), (), count_tokens=len, max_total_passages=bad)

    def test_disabled_scoring_and_short_documents(self):
        with patch.dict("os.environ", STATED_RERANKER="0"), self.assertRaisesRegex(ValueError, "disabled"):
            FilingSearch.configured()
        scorer = Mock()
        with RecordStore(":memory:") as db:
            doc = db.ingest_source(description="A", document_text="€4", author_id="a")
            self.assertEqual(FilingSearch(reranker=scorer).ranges(db, doc, "Cost?"), [(0, 4)])
            scorer.score.assert_not_called()
