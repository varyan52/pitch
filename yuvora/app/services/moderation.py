"""Fast, zero-dependency offensive-term moderation for English and Indian/Hinglish text."""

from __future__ import annotations

import re

OFFENSIVE_MESSAGE = "Please remove inappropriate or offensive language before submitting."

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")
_TOKEN_RE = re.compile(r"\S+")
_LEET_MAP = str.maketrans({"@": "a", "0": "o", "1": "i", "3": "e", "$": "s"})
_HAS_ALPHA_OR_LEET_RE = re.compile(r"[a-z@$!]")
_INLINE_BANG_RE = re.compile(r"!(?=[a-z0-9@$])")

# Single-word terms matched with strict word boundaries to avoid false positives on
# normal words like "Shimla", "Kochi", "assessment", "class", "analytics", "assistant".
_SINGLE_WORDS: tuple[str, ...] = (
    # English profanity & severe slurs
    "fuck",
    "fucker",
    "fuckers",
    "fucking",
    "fucked",
    "fucks",
    "motherfucker",
    "motherfucking",
    "shit",
    "shitty",
    "bullshit",
    "bitch",
    "bitches",
    "bitching",
    "bastard",
    "bastards",
    "asshole",
    "assholes",
    "arsehole",
    "dick",
    "dickhead",
    "cock",
    "cunt",
    "cunts",
    "slut",
    "sluts",
    "whore",
    "whores",
    "pussy",
    "nigger",
    "niggers",
    "nigga",
    "niggas",
    "faggot",
    "faggots",
    "retard",
    "retarded",
    "chink",
    "kike",
    "spic",
    "porn",
    "porno",
    "blowjob",
    "handjob",
    # Indian / Hinglish abuses & severe slurs
    "chutiya",
    "chutiye",
    "chutiyapa",
    "chootiya",
    "madarchod",
    "maderchod",
    "madarchodh",
    "bhenchod",
    "behenchod",
    "bhenchodd",
    "bhosdike",
    "bhosdi",
    "bhosda",
    "bhosada",
    "bhosadi",
    "bsdk",
    "gandu",
    "gaandu",
    "gaand",
    "harami",
    "haramkhor",
    "haramzada",
    "haramzadi",
    "kamina",
    "kamine",
    "kameena",
    "kameene",
    "kutta",
    "kutte",
    "kutiya",
    "kuttiya",
    "randi",
    "raandi",
    "randwa",
    "laude",
    "lauda",
    "lavde",
    "lavda",
    "loda",
    "lode",
    "lund",
    "chodu",
    "chodna",
    "chudai",
    "chut",
    "jhant",
    "jhaant",
    "jhatu",
    "tatti",
    "ullu",
    "chhakka",
    "chakka",
    "bhadwa",
    "bhadwe",
    "dalla",
    "dalle",
    "suar",
    "hijda",
    "chamar",
    "bhangi",
)

# Multi-word abusive or scam-bait phrases (matched on whitespace-normalized text).
_PHRASES: tuple[str, ...] = (
    "son of a bitch",
    "piece of shit",
    "fuck off",
    "fuck you",
    "teri maa",
    "teri behen",
    "maa ki chut",
    "behen ki",
    "baap ka",
    "send nudes",
    "escort service",
    "pay registration fee",
    "pay joining fee",
    "pay security deposit",
    "double your money",
    "get rich quick",
    "wire transfer upfront",
    "cvv number",
    "atm pin",
    "bank pin",
)


def _repeat_regex(word: str) -> str:
    """Turn a word into a regex that tolerates elongated repeated characters."""
    parts: list[str] = []
    idx = 0
    n = len(word)
    while idx < n:
        ch = word[idx]
        run = 1
        while idx + run < n and word[idx + run] == ch:
            run += 1
        escaped = re.escape(ch)
        if run >= 2:
            parts.append(f"{escaped}{{{run},}}")
        else:
            parts.append(f"{escaped}+")
        idx += run
    return "".join(parts)


def _phrase_regex(phrase: str) -> str:
    return r"\s+".join(_repeat_regex(part) for part in phrase.split())


_OFFENSIVE_RE = re.compile(
    r"\b(?:"
    + "|".join([_repeat_regex(w) for w in _SINGLE_WORDS] + [_phrase_regex(p) for p in _PHRASES])
    + r")\b"
)


def _normalize_token(match: re.Match[str]) -> str:
    token = match.group(0)
    if not _HAS_ALPHA_OR_LEET_RE.search(token):
        return token
    token = _INLINE_BANG_RE.sub("i", token)
    return token.translate(_LEET_MAP)


def _normalize(text: str) -> str:
    cleaned = _ZERO_WIDTH_RE.sub("", text).lower()
    return _TOKEN_RE.sub(_normalize_token, cleaned)


def find_offensive_term(text: str | None) -> bool:
    """Return True if text contains an offensive, abusive, or scam-bait term."""
    if not text or not isinstance(text, str):
        return False
    normalized = _normalize(text)
    return bool(_OFFENSIVE_RE.search(normalized))


def check_content(*texts: str | None) -> str | None:
    """Return a polite user-facing message if any text is flagged, else None."""
    for text in texts:
        if find_offensive_term(text):
            return OFFENSIVE_MESSAGE
    return None
