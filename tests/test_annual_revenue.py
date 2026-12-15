from importlib.util import find_spec
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore, extract_revenue, revenue_quality
from stated.annual_revenue import _contains_amount, _support


class AmountTests(unittest.TestCase):
    def test_magnitude_in_the_cited_passage(self):
        self.assertTrue(_contains_amount("sales_prior", 1234.5, "Revenue (thousands) $1,234,500"))
        self.assertTrue(_contains_amount("volume_usd", -2100, "Lower sales of $2.1 billion"))
        self.assertFalse(_contains_amount("price", 2, "Profit increased 12%"))
        self.assertFalse(_contains_amount("volume", .2, "Volume 200,000 units"))

    def test_reported_zeros_need_matching_sales_labels(self):
        by_row = "Net sales growth\n| Volume | —% | 2% |\n| Currency | 3% | —% |"
        self.assertTrue(_contains_amount("volume", 0, by_row))
        self.assertFalse(_contains_amount("currency", 0, by_row))
        self.assertFalse(_contains_amount("volume_usd", 0, by_row))
        self.assertFalse(_contains_amount("sales", 0, by_row))
        self.assertFalse(_contains_amount("volume", 0, "Sales were flat. Volume was essentially flat."))
        self.assertFalse(_contains_amount("volume", 0, "Change in profit\n| Volume | —% |"))
        self.assertFalse(_contains_amount("volume", 0, "Sales\n| Volume |  | —% |"))
        self.assertTrue(_contains_amount("currency", 0, "Sales\n| Foreign currency exchange | Flat |"))
        by_col = ("| Sales | Price | Volume | Currency |\n| --- | --- | --- | --- |\n"
                  "| Europe | —% | 2% | 1% |\n| Total | 3% | 4% | —% |")
        self.assertTrue(_contains_amount("currency", 0, by_col))
        self.assertFalse(_contains_amount("price", 0, by_col))
        self.assertFalse(_contains_amount("currency", 0, by_col.replace("Total", "Americas")))

    def test_supplement_needs_correlated_figures_in_one_passage(self):
        values = dict(rq_sales=(514, (1,)), rq_sales_prior=(500, (1,)),
                      rq_price=(6, (1,)), rq_volume=(-3, (1,)), rq_currency=(0, (1,)))
        texts = ("Headline", "Sales $514", "Sales $500", "Sales $514, cost $300",
                 "Price +6% on sales", "Volume -3%", "Sales $514 vs $500",
                 "Sales price +6%, volume -3%, currency +1%")
        self.assertEqual(_support(values, texts), {"rq_sales": [7], "rq_sales_prior": [7]})
        full = "Sales price +6%, volume -3%\n| Currency | —% |"
        self.assertEqual(_support(values, (full,) + texts[1:]), {"rq_sales": [7], "rq_sales_prior": [7]})
        self.assertEqual(_support(values, ("Headline", full)),
                         {"rq_price": [2], "rq_volume": [2], "rq_currency": [2]})
        self.assertFalse(_support(values, ("Headline", full.replace("%", " dollars"))))
        self.assertFalse(_support(values, ("Headline", full.replace(", volume", "\n\nvolume"))))
        self.assertFalse(_support({"rq_sales": (514, (1,))}, texts))


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class AnnualReadingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "research.sqlite"
        with RecordStore(self.path) as store:
            entity = store.create("Entity", text="Company", attributes={"cik": "123"}, author_id="test")
            for day, year in (("2023-12-30", 2022), ("2024-02-01", 2023), ("2025-02-02", 2024)):
                text = f"FY{year} net sales $105 vs $100. Price +6%, volume -1%. Inventory $25 vs $20."
                doc = store.ingest_source(description=f"Company 10-K FY{year}", document_text=text,
                                          attributes=dict(form="10-K", published=day+"T23:00:00Z",
                                                          fiscal_year=year, url=f"report/{year}"), author_id="test")
                store.create_link(doc.id, entity.id, "about", author_id="test")
        self.plan = dict(db=self.path, ciks=[123], start="2024-01-01", end="2025-01-31")

    @staticmethod
    def answer(prompt, **kwargs):
        values = dict.fromkeys(re.findall(r"^(rq_\w+) \(", prompt, flags=re.M))
        values.update(rq_sales=[105, [1]], rq_sales_prior=[100, [1]], rq_price=[6, [1]], rq_volume=[-1, [1]],
                      rq_inventory=[75, [1]], rq_inventory_prior=[20, [1]])
        return json.dumps(dict(period="FY2023", values=values))

    def test_new_annual_reports_only_and_checked_readings_survive_resume(self):
        with patch("stated.annual_revenue.ClaudeCode") as harness:
            harness.return_value.answer_filing.side_effect = self.answer
            inputs = extract_revenue(**self.plan)
            repeat = extract_revenue(**self.plan)
            self.assertEqual(harness.return_value.answer_filing.call_count, 1)
        self.assertEqual(repeat.attrs["usage"]["calls"], 0)
        self.assertEqual(inputs.date.tolist(), ["2024-03-31"])
        self.assertEqual(inputs.url.tolist(), ["report/2023"])
        self.assertEqual(inputs.excluded.iloc[0], ["inventory"])
        self.assertTrue(inputs.inventory.isna().all())
        with RecordStore(self.path, read_only=True) as store:
            value = store.read(inputs.evidence.iloc[0]["price"])
            self.assertIn("Price +6%", value.attributes["citations"][0]["quote"])
        self.assertAlmostEqual(revenue_quality(repeat).pricing_dependence.iloc[0], 1)

    def test_supplement_is_stored_with_original_citation_and_survives_resume(self):
        def split(db, doc, queries, **kwargs):
            text = db.read_source_text(doc.id)
            cut = text.index("net sales")
            return [(0, cut, text[:cut]), (cut, len(text), text[cut:])]

        with patch("stated.single_reading.excerpt", split), patch("stated.annual_revenue.ClaudeCode") as harness:
            harness.return_value.answer_filing.side_effect = self.answer
            first = extract_revenue(**self.plan)
            repeat = extract_revenue(**self.plan)
            self.assertEqual(harness.return_value.answer_filing.call_count, 1)
        self.assertEqual(first.sales.tolist(), [105])
        self.assertEqual(repeat.price.tolist(), [6])
        self.assertIn("inventory", repeat.excluded.iloc[0])
        with RecordStore(self.path, read_only=True) as store:
            for key in ("sales", "sales_prior", "price", "volume"):
                citations = store.read(first.evidence.iloc[0][key]).attributes["citations"]
                self.assertEqual(len(citations), 2)
                self.assertIn("FY2023", citations[0]["quote"])
                self.assertIn("Price +6%", citations[1]["quote"])

    def test_different_period_cannot_be_combined_with_the_report(self):
        with patch("stated.annual_revenue.ClaudeCode") as harness:
            harness.return_value.answer_filing.side_effect = lambda p, **kw: self.answer(p).replace("FY2023", "FY2022")
            inputs = extract_revenue(**self.plan)
        self.assertIn("price", inputs.excluded.iloc[0])
        self.assertTrue(revenue_quality(inputs).sales_growth.isna().all())
