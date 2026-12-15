"""Design a filing screen and reading instructions from a measurement question."""

import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import time

from stated.harness import ClaudeCode, SKILLS


TASK = (
    'Design a screened filing feature for the following user. There is no existing definition in this '
    'trial. Return ONLY a JSON object with two keys "instructions" (string, at most 150 words) and '
    '"rules" (JSON array, no regex or code).\n'
    '\n'
    'Instructions are for a category feature. Use exactly "yes" for a qualifying actual disclosure in any '
    'business during the current reported quarter, year to date or year, "other" for a clear alternative '
    'meaning, null for insufficient, ambiguous or undated evidence. Include explicit exclusions. Use only '
    'the most recently accepted 10-K or 10-Q in the cutoff calendar quarter. Exclude hypothetical risks, '
    'prior periods alone and forecasts. Ask for the period end from the title as period and a very short '
    'reason. The reader receives only the passages, never the rules.\n'
    '\n'
    'Rules are OR alternatives. Each rule is a list of 1 to 3 groups. Each group is a list of 1 to 20 '
    'alternative nonempty literal English words or phrases with at most 60 characters each. Use spaces '
    'for whitespace or hyphens. Case-insensitive whole words, with an optional single * only at the END '
    'of a term to match further letters. A rule matches a term from the FIRST group when it also has a '
    'term from EACH other group within 160 characters either side, in any order. Give 2 to 6 rules. '
    'Structure example for unrelated topic: [[["factory shutdown*","plant '
    'closure*"]],[["plant*","factor*"],["shut*","closed"]]]. Windows are centered on first-group hits. '
    'Think carefully about coverage of real MD&A language. No commentary or markdown.\n'
)


def term(value):
    if not isinstance(value, str) or len(value) > 60 or not re.fullmatch(r"[A-Za-z]+(?:[ -][A-Za-z]+)*\*?", value):
        raise ValueError("Use English words separated by spaces or hyphens and optionally a final *.")
    words = re.split("[ -]", value.lower().rstrip("*"))
    return r"\b" + r"[\s-]+".join(words) + (r"[a-z]*" if value.endswith("*") else "") + r"\b"


def compile_plan(plan):
    if not isinstance(plan, dict) or set(plan) != {"instructions", "rules"}:
        raise ValueError("Provide just instructions and rules.")
    text = plan["instructions"]
    if not isinstance(text, str) or not 1 <= len(text.split()) <= 150:
        raise ValueError("Write 1 to 150 words of instructions.")
    if not isinstance(plan["rules"], list) or not 2 <= len(plan["rules"]) <= 6:
        raise ValueError("Give 2 to 6 rules.")
    anchors = {}
    for rule in plan["rules"]:
        if not isinstance(rule, list) or not 1 <= len(rule) <= 3:
            raise ValueError("Give 1 to 3 groups per rule.")
        for group in rule:
            if isinstance(group, list) and len(group) > 20:
                raise ValueError("A group contains more than 20 terms. Keep 1 to 20 terms in each group.")
            if not isinstance(group, list) or not group:
                raise ValueError("Keep 1 to 20 terms in each group.")
        required = [re.compile("|".join(map(term, group))) for group in rule[1:]]
        for phrase in rule[0]:
            pattern = re.compile(term(phrase))
            first = re.split("[ -]", phrase.lower().rstrip("*"))[0]
            anchors.setdefault(first, []).append((pattern, required))
    return anchors


def positions(text, anchors):
    # Preserve character offsets even for letters that expand under Unicode lowercasing.
    folded = text.lower()
    if len(folded) != len(text):
        folded = "".join(c.lower()[0] for c in text)
    found = set()
    for first, rules in anchors.items():
        at = folded.find(first)
        while at != -1:
            for pattern, required in rules:
                match = pattern.match(folded, at)
                if not match:
                    continue
                # One extra character prevents a clipped partial word from passing a boundary check.
                nearby = folded[max(0, at - 161):match.end() + 161]
                start = int(at > 160)
                stop = len(nearby) - int(match.end() + 160 < len(folded))
                if all((m := group.search(nearby, start)) and m.end() <= stop for group in required):
                    found.add(at)
                    break
            at = folded.find(first, at + 1)
    return sorted(found)


def design(question, harness, *, feedback=""):
    skill = (SKILLS / "stated-feature-design/SKILL.md").read_text(encoding="utf-8")
    prompt = "Apply this Stated skill to the design task below.\n" + "\n\n".join([skill, TASK, question])
    if feedback:
        prompt += "\n\n" + feedback
    attempts = []
    for attempt in range(2):
        usage = {}
        with tempfile.TemporaryDirectory() as cwd:
            started = time.monotonic()
            answer = harness.answer(prompt, cwd=cwd, timeout=180, usage=usage)
            attempts.append(dict(answer=answer, usage=usage, seconds=time.monotonic() - started))
        try:
            plan = json.loads(answer)
            compile_plan(plan)
            return dict(question=question, plan=plan, attempts=attempts)
        except ValueError as error:
            attempts[-1]["error"] = str(error)
            if attempt:
                break
            prompt += (f"\n\nYour previous output failed the schema:\n{answer}\n\nFix only this format error: "
                       f"{error} Return the complete valid JSON object.")
    return dict(question=question, plan=None, attempts=attempts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("question")
    args = parser.parse_args()
    os.environ["ANTHROPIC_MODEL"] = "claude-haiku-5-5"
    if args.output.exists():
        parser.error("choose a new output file")
    result = design(args.question, ClaudeCode())
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    if result["plan"] is None:
        raise SystemExit("invalid design after two attempts, see the saved output")
