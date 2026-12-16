from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from stated import geographic_exposure, revenue_quality
from stated import examples


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class OfflineExamples(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no model calls")))

    def test_installed_examples(self):
        output = StringIO()
        with redirect_stdout(output):
            examples.main([])
        for text in ("Cirrus Logic FY2025  -10.3%", "Skyworks FY2025  +4.1%", "price +19.0 pts",
                     "volume -5.0 pts", "Applied Materials", "+10.8 pts", "-8.3 pts"):
            self.assertIn(text, output.getvalue())

    def test_sources_and_units(self):
        rows, totals = examples.geography()
        for data in [examples.suppliers(), examples.drivers(), rows]:
            self.assertTrue(data.url.str.startswith("https://www.sec.gov/Archives/edgar/data/").all())
            self.assertTrue(data.cik.str.fullmatch("[0-9]{10}").all())
        self.assertTrue(revenue_quality(examples.drivers()).sales_growth.notna().all())
        self.assertEqual(rows.url.nunique(), 19)
        result = geographic_exposure(rows, totals, country="China")
        self.assertTrue(result.status.eq("ok").all())
        self.assertEqual(result.country_contribution.count(), 10)
        self.assertTrue(result.loc[result.basis == "billing", "country_share"].isna().all())
        row = result.query('company == "Applied Materials" and period == "FY2024"').iloc[0]
        self.assertAlmostEqual(row.country_contribution, (10117 - 7247) / 26517)
        self.assertAlmostEqual(row.rest_of_world_contribution, (17059 - 19270) / 26517)
        self.assertAlmostEqual(row.sales_growth, 27176 / 26517 - 1)
        self.assertNotEqual(row.url, row.prior_url)

    def test_published_walkthrough(self):
        guide = Path(__file__).resolve().parents[1] / "docs/examples/README.md"
        blocks = re.findall(r"```python\n(.*?)```", guide.read_text(encoding="utf-8"), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        with redirect_stdout(StringIO()):
            namespace = {}
            for code in blocks:
                exec(compile(code, str(guide), "exec"), namespace)

    def test_factor_example_and_local_file(self):
        from tempfile import TemporaryDirectory
        from stated import factor_returns

        series = geographic_exposure(*examples.geography(), country="China")
        market = examples.simulated_returns()
        result = factor_returns(series, market, feature="country_share", normalize=True)
        self.assertEqual(result.covered.tolist(), [5, 5])
        self.assertEqual(result.eligible.tolist(), [6, 6])
        self.assertAlmostEqual(result.factor_return.mean(), 0)
        self.assertAlmostEqual(result.incremental_r2.iloc[0], .891, places=3)
        simulated, supplied = StringIO(), StringIO()
        with redirect_stdout(simulated):
            examples.main(["factors"])
        self.assertIn("Simulated", simulated.getvalue())
        with TemporaryDirectory() as tmp, redirect_stdout(supplied):
            path = Path(tmp) / "local.csv"
            market.to_csv(path, index=False)
            examples.main(["factors", "--returns", str(path)])
        self.assertNotIn("Simulated", supplied.getvalue())
        for table in (simulated, supplied):
            self.assertIn("-0.80%", table.getvalue())
            self.assertIn("+0.80%", table.getvalue())

    def test_factor_walkthrough(self):
        guide = Path(__file__).resolve().parents[1] / "docs/factors.md"
        section = guide.read_text(encoding="utf-8").split("## Bring your own returns")[0]
        code, = re.findall(r"```python\n(.*?)```", section, re.S)
        with redirect_stdout(StringIO()):
            exec(compile(code, str(guide), "exec"), {})

    def test_terminal_entry_point_ignores_the_research_database(self):
        from tempfile import TemporaryDirectory
        from stated.cli import main

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "unused.sqlite"
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["--db", str(db), "examples"]), 0)
                self.assertEqual(main(["examples", "factors"]), 0)
            self.assertFalse(db.exists())
            self.assertIn("Simulated returns", output.getvalue())
            self.assertIn("Chemours", output.getvalue())
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(main(["examples", "--returns", "unused"]), 1)
                self.assertEqual(main(["--as-of", "2024-03-31", "examples"]), 1)
                self.assertEqual(main(["examples", "factors", "--returns", str(db)]), 1)
            self.assertIn("without a cutoff", errors.getvalue())
            self.assertIn("factors --returns", errors.getvalue())

    def test_readme_examples_from_the_installed_package(self):
        guide = Path(__file__).resolve().parents[1] / "README.md"
        sections = guide.read_text(encoding="utf-8").split("## ")
        for name in ("Derive a feature offline", "Use a feature as a factor"):
            section, = (s for s in sections if s.startswith(name))
            code, = re.findall(r"```python\n(.*?)```", section, re.S)
            with redirect_stdout(StringIO()):
                exec(compile(code, str(guide), "exec"), {})

    def test_transcript_example_and_bounds(self):
        from stated.cli import main

        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["examples", "transcripts"]), 0)
        for text in ("Cisco Systems", "2025-03-31  1 visible  Q2 product orders were up 29%",
                     "2025-06-30  2 visible  Q3 product orders were up 20%", "General Motors", "15.4%", "unknown"):
            self.assertIn(text, output.getvalue())
        calls = examples.guidance()
        self.assertEqual(calls.url.nunique(), 8)
        self.assertTrue(calls.url.str.startswith("https://www.fool.com/").all())
        hpe = calls[calls.company == "HPE"]
        self.assertAlmostEqual(examples.relative_width(hpe), .04 / 1.74)
        for frame in (calls, hpe.assign(low=None), hpe.assign(low=3), hpe.assign(low=-1),
                      calls[calls.company == "Accenture"]):
            self.assertIsNone(examples.relative_width(frame))

    def test_document_guides_are_executable(self):
        from contextlib import chdir
        from tempfile import TemporaryDirectory

        root = Path(__file__).resolve().parents[1]
        scope = {}
        with TemporaryDirectory() as folder, chdir(folder), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            readme = (root / "README.md").read_text(encoding="utf-8").split("## Bring your own text")[1].split("## ")[0]
            setup, live = re.findall(r"```python\n(.*?)```", readme, re.S)
            exec(setup, scope)
            q2 = '{"value":29,"text":"Product orders grew 29%.","passages":[1]}'
            q3 = '{"value":20,"text":"Product orders grew 20%.","passages":[1]}'
            with patch("stated.harness.ClaudeCode.answer_filing", side_effect=[q2, q2, q3]):
                exec(live, scope)
            guide = (root / "docs/examples/transcripts.md").read_text(encoding="utf-8")
            offline, load, preview, run = re.findall(r"```python\n(.*?)```", guide, re.S)
            exec(offline, scope)
            exec(load, scope)
            result = '{"period":"FY2025","rows":[{"basis":["adjusted",[1]],"low":[3.68,[1]],"high":[3.74,[1]]}]}'
            update = result.replace("3.68", "3.77").replace("3.74", "3.79")
            with patch("stated.harness.ClaudeCode.answer_filing", side_effect=[result, result, update]):
                exec(preview, scope)
                exec(run, scope)
            self.assertAlmostEqual(scope["width"].relative_width.iloc[0], .06 / 3.71)
            self.assertAlmostEqual(scope["width"].relative_width.iloc[1], .02 / 3.78)
