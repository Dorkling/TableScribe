"""Heuristic glossary-term suggestions from recap text.

Pure and deterministic (no LLM, no network): scans recap markdown for proper
nouns the campaign glossary/roster doesn't already know, so a DM can grow the
fantasy-name list that primes transcription. Noisy by design; the DM accepts or
ignores each suggestion in the UI.
"""

import re
from collections import Counter
from collections.abc import Iterable

# Capitalized word or run of capitalized words (allowing ' and - inside names).
_PROPER = re.compile(r"[A-Z][a-zA-Z'’\-]+(?:\s+[A-Z][a-zA-Z'’\-]+)*")

# Common capitalized words and recap section headers that aren't campaign nouns.
_STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "but",
    "or",
    "if",
    "so",
    "then",
    "this",
    "that",
    "these",
    "those",
    "he",
    "she",
    "it",
    "they",
    "we",
    "you",
    "i",
    "his",
    "her",
    "their",
    "our",
    "your",
    "my",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "into",
    "of",
    "on",
    "to",
    "with",
    "after",
    "before",
    "when",
    "while",
    "where",
    "who",
    "what",
    "why",
    "how",
    "tldr",
    "tl",
    "dr",
    "happened",
    "key",
    "decisions",
    "combat",
    "outcomes",
    "npcs",
    "loot",
    "rewards",
    "open",
    "threads",
    "memorable",
    "quotes",
    "loose",
    "ends",
    "next",
    "session",
    "prep",
    "player",
    "recap",
    "story",
    "current",
    "situation",
    "the story so far",
    "left",
    "off",
    "party",
    "roll",
    "initiative",
}


def _normalize(term: str) -> str:
    return re.sub(r"\s+", " ", term.strip())


def _known_set(known: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for entry in known:
        for chunk in re.split(r"[,\n]", entry):
            phrase = _normalize(chunk).lower()
            if phrase:
                out.add(phrase)
                for word in phrase.split():
                    out.add(word)
    return out


def suggest_glossary_terms(
    texts: Iterable[str], known: Iterable[str], limit: int = 20
) -> list[str]:
    """Return up to `limit` candidate proper-noun terms, most frequent first,
    excluding stopwords and anything already known (glossary terms + roster)."""
    known_set = _known_set(known)
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for text in texts:
        for match in _PROPER.findall(text or ""):
            term = _normalize(match)
            key = term.lower()
            if key in known_set or key in _STOPWORDS:
                continue
            # A single-word candidate whose only word is a stopword is dropped;
            # multiword phrases are kept if any word is meaningful.
            words = [w for w in key.split() if w not in _STOPWORDS]
            if not words:
                continue
            counts[key] += 1
            display.setdefault(key, term)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [display[key] for key, _count in ranked[:limit]]
