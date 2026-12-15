import importlib.util
import json
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[1] / "docs/examples/inventory/design.py"
spec = importlib.util.spec_from_file_location("filing_design", path)
design = importlib.util.module_from_spec(spec)
spec.loader.exec_module(design)


class FilingDesignTests(unittest.TestCase):
    plan = dict(instructions="Report a plant shutdown.", rules=[
        [["plant*", "site*"], ["closed", "shut*"], ["temporary", "temporarily"]],
        [["factory shutdown*"]],
    ])

    def test_alternatives_proximity_and_offsets(self):
        screen = design.compile_plan(self.plan)
        text = "İ Temporarily shut two plants. FACTORY-shutdowns. Factory\nshutdown."
        self.assertEqual(design.positions(text, screen),
                         [text.index("plants"), text.index("FACTORY"), text.index("Factory")])
        self.assertEqual(design.positions("Closed site.", screen), [])
        self.assertEqual(design.positions("Transplant temporarily closed.", screen), [])
        for padding in (153, 154):
            text = "temporary plants" + " " * padding + "closed"
            self.assertEqual(design.positions(text, screen), [10])
        self.assertFalse(design.positions("temporary plants" + " " * 155 + "closed", screen))
        self.assertFalse(design.positions("temporary plants" + " " * 154 + "closedown", screen))

    def test_rejects_code_empty_and_oversized_plans(self):
        for invalid in ([], "term", [["a.*"]], [["*"]], [[""]], [["x"] * 21], [["a" * 61]], [["a"]] * 4):
            with self.subTest(rule=invalid), self.assertRaises(ValueError):
                design.compile_plan(dict(self.plan, rules=[invalid, [["valid"]]]))
        for invalid in (None, {}, dict(self.plan, instructions=" "), dict(self.plan, extra=1)):
            with self.assertRaises(ValueError):
                design.compile_plan(invalid)

    def test_repair_uses_only_format_error_and_counts_both_calls(self):
        class Designer:
            def __init__(self, result):
                self.prompts = []
                self.result = result

            def answer(self, prompt, *, cwd, usage, timeout):
                self.prompts.append(prompt)
                usage["output_tokens"] = 10
                return "{}" if len(self.prompts) == 1 else self.result

        for reply, expected in [(json.dumps(self.plan), self.plan), ("malformed", None)]:
            harness = Designer(reply)
            result = design.design("Which plants closed?", harness)
            self.assertIn("Which plants closed?", harness.prompts[0])
            self.assertIn("Provide just instructions", harness.prompts[1])
            self.assertEqual(result["plan"], expected)
            self.assertEqual(sum(a["usage"]["output_tokens"] for a in result["attempts"]), 20)
            self.assertEqual(len(harness.prompts), 2)
