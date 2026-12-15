from importlib.util import find_spec
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore, extract_revenue, revenue_quality
from stated.annual_revenue import _contains_amount


class AmountTests(unittest.TestCase):
    def test_magnitude_in_the_cited_passage(self):
        self.assertTrue(_contains_amount("sales_prior", 1234.5, "Revenue (thousands) $1,234,500"))
        self.assertTrue(_contains_amount("volume_usd", -2100, "Lower sales of $2.1 billion"))
        self.assertFalse(_contains_amount("price", 2, "Profit increased 12%"))
        self.assertFalse(_contains_amount("volume", .2, "Volume 200,000 units"))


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

    def test_different_period_cannot_be_combined_with_the_report(self):
        with patch("stated.annual_revenue.ClaudeCode") as harness:
            harness.return_value.answer_filing.side_effect = lambda p, **kw: self.answer(p).replace("FY2023", "FY2022")
            inputs = extract_revenue(**self.plan)
        self.assertIn("price", inputs.excluded.iloc[0])
        self.assertTrue(revenue_quality(inputs).sales_growth.isna().all())
