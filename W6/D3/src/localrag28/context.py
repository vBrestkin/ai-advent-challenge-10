"""Two compact context strategies adapted from Week 2."""
import re

from rag23.search import identifiers, tokens


SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?…])\s+|\n+")
EXTRACT_CHARS = 225


def _excerpt(query, text):
    focus = set(tokens(query))
    exact = {value.casefold() for value in identifiers(query)}
    pieces = [piece.strip() for piece in SENTENCE_BOUNDARY.split(text) if piece.strip()]
    candidates = [piece for piece in pieces if len(piece) <= EXTRACT_CHARS]
    if not candidates:
        return None

    def rank(piece):
        present = set(tokens(piece))
        return len(present & exact), len(present & focus)

    return max(candidates, key=rank)


def select_context(query, hits, mode):
    if mode == "full":
        return hits
    if mode == "window":
        return hits[:1]
    if mode != "extract":
        raise ValueError(f"Unknown context policy: {mode}")
    retained = []
    for hit in hits:
        text = _excerpt(query, hit["text"])
        if text:
            retained.append({**hit, "text": text})
    return retained
