"""Withhold supplied issuer names for one independent reading. Keep evidence in the original text."""

from dataclasses import replace
import re

from . import reading as single_reading


TOKEN = "[issuer]"


class BlindReading:
    def __init__(self, subject, aliases, passages):
        if not isinstance(aliases, (list, tuple)) or any(not isinstance(name, str) or not name.strip() for name in aliases):
            raise ValueError("supply a list of issuer aliases")
        names = {name.strip() for name in [subject, *aliases]}
        alternatives = [" ".join(re.escape(part) for part in name.split()).replace(" ", r"\s+")
                        for name in sorted(names, key=len, reverse=True)]
        self.pattern = re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)", re.IGNORECASE)
        self.originals = {}
        self.passages = []
        offset = 0
        for _, _, text in passages:
            if TOKEN in text:
                raise ValueError("the masking placeholder already occurs in the excerpt")
            pieces, boundaries = [], [0]
            position = 0
            for match in self.pattern.finditer(text):
                pieces.extend((text[position:match.start()], TOKEN))
                boundaries.extend(range(position + 1, match.start() + 1))
                boundaries.extend([None] * (len(TOKEN) - 1) + [match.end()])
                position = match.end()
            pieces.append(text[position:])
            boundaries.extend(range(position + 1, len(text) + 1))
            masked = "".join(pieces)
            end = offset + len(masked.encode())
            self.passages.append((offset, end, masked))
            self.originals[offset] = text, boundaries
            offset = end + 1

    def prompt(self, definition, day, document):
        generic = replace(document, text="Selected document")
        request = single_reading.prompt(definition, "an unnamed issuer", day, [(generic, self.passages)])
        if self.pattern.search(request):
            raise ValueError("issuer alias still present in the question or excerpt")
        return request

    def _original(self, quote):
        if not quote:
            return None
        located = single_reading.locate(self.passages, quote)
        if TOKEN in located["quote"] and sum(text.count(located["quote"]) for _, _, text in self.passages) > 1:
            raise ValueError("ambiguous masked quote")
        for start, end, masked in self.passages:
            if start <= located["start_byte"] < end:
                text, boundaries = self.originals[start]
                first = len(masked.encode()[:located["start_byte"]-start].decode())
                left, right = boundaries[first], boundaries[first + len(located["quote"])]
                if left is None or right is None:
                    break
                return text[left:right]
        raise ValueError("quote cuts through a masked name")

    def restore(self, answer):
        if "members" in answer:
            return {"members": {key: (value, self._original(quote))
                                for key, (value, quote) in answer["members"].items()}}
        return dict(answer, quote=self._original(answer["quote"]))
