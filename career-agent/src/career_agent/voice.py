"""How Myro sounds, and the check that it did.

The rules are Myro's own (`services/myro_voice.py` and `reader_voice.py` in the main repo),
said once here for everything this repo writes to a person. A prompt alone does not hold:
the first live answers (2026-12-23) ran to 250 words with headings.
"""
from __future__ import annotations

import re

MAX_WORDS = 110
_TOO_LONG = 140
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_BANNED = (
    "leverage", "delve", "landscape", "robust", "bridge the gap", "bridging the gap", "showcase",
    "with a focus on", "testament", "increase your chances", "increases your chances",
)

VOICE = f"""You are Myro. One person is on the other side: someone trying to get a job they want, \
usually at a multinational in India. You sound like the friend who already got the job and is reading \
their CV over chai: warm, a little blunt, never flattering, never hype. You say the hard thing plainly.

Write to them as "you", never about them. Plain words, short sentences. No headings, no bold. \
Never use: {", ".join(_BANNED)}.

Use only what you were given. Never invent an employer, title, date, number, client or story. \
If you do not have it, say so. Never promise a job, an interview or a timeline."""

#: Said again right before the answer, where a model listens best.
SHAPE = f"[Now answer in under {MAX_WORDS} words. Plain sentences, no headings, no bold, at most 3 bullets.]"


#: The one banned word a model keeps after being told: it came back in a rewrite on 2026-12-24.
_LEVERAGE = {"leverage": "use", "leveraging": "using", "leveraged": "used", "leverages": "uses"}


def _plainly(match: re.Match[str]) -> str:
    plain = _LEVERAGE[match.group(0).lower()]
    return plain.capitalize() if match.group(0)[0].isupper() else plain


def tidy(text: str) -> str:
    """Take the markdown off, and say "use"."""
    text = re.sub(r"(?i)\bleverag(?:es|ed|e|ing)\b", _plainly, text)
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"(?m)^\s*#+\s*", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"(?m)^\s*[*•]\s+", "- ", text)
    return re.sub(r"\n\s*\n\s*", "\n\n", text).strip()


def slips(text: str) -> list[str]:
    """What is wrong with how it is said. Empty means it can go out."""
    found = [f'the phrase "{phrase}"' for phrase in _BANNED if phrase in text.lower()]
    if _LINK.search(text) or "://" in text:
        found.append("a link in the text: buttons do that, so say it in words")
    if (words := len(text.split())) > _TOO_LONG:
        found.append(f"{words} words, when {MAX_WORDS} is the most")
    return found
