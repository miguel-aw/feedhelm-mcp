"""The always-on sensitive screens: comments only a person may answer.

Built-in keyword lists (English and Brazilian Portuguese) live in `data/screens_*.toml`, are validated
on load, and cannot be switched off by the person's rules. Matching is deliberately conservative: a
false alarm sends one comment to a human, a miss could leave an automatic reply under someone who
needs a person. The text is already normalised (NFKC, controls and zero-width characters removed,
casefolded, cut to a hard window). On top of that this module undoes light obfuscation: accents,
spaced-out letters (`s u i c i d e`), light leetspeak (`su1c1de`) and stretched letters (`suiciiide`).

Pure and bounded: only linear, unnested patterns on a window of a few thousand characters. It returns
an enum, never text. If the data cannot be loaded it fails closed: every comment needs a person.
"""

import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from typing import Final

from feedhelm_mcp.autoreply.model import SCREEN_WINDOW, NeedsHuman
from feedhelm_mcp.autoreply.rules import fold

# Priority order: the first category that matches is the reason shown.
CATEGORIES: Final = (
    "crisis",
    "violence",
    "hate",
    "sexual",
    "personal_data",
    "spam",
    "off_platform",
    "impersonation",
    "advice",
    "politics_religion",
)
LANGUAGES: Final = ("en", "pt-BR")
MAX_WORDS: Final = 300
SQUASH_MIN: Final = 5
_WORD: Final = re.compile(r"[a-z0-9'-][a-z0-9' .-]{0,46}[a-z0-9'-]")
_TOP_KEYS: Final = frozenset({"version", *CATEGORIES})
_LEET: Final = str.maketrans("013457$@!", "oieastsai")
_REPEATS: Final = re.compile(r"(.)\1+")
_RUN: Final = re.compile(r"(?<!\w)\w(?:[\s.,*_-]+\w){3,}(?!\w)")
_NOT_ALNUM: Final = re.compile(r"[^0-9a-z]")
_PHONE: Final = re.compile(r"(?:\d[\s().+-]{0,3}){9,}")


class ScreenDataError(Exception):
    """A shipped data file is not valid. Carries no text from the file."""


@dataclass(frozen=True)
class Screen:
    words: tuple[str, ...]
    stems: tuple[str, ...]


def _strings(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > MAX_WORDS:
        raise ScreenDataError(label)
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _WORD.fullmatch(item):
            raise ScreenDataError(label)
        out.append(item)
    return tuple(dict.fromkeys(out))


def parse_screens(raw: bytes) -> dict[str, Screen]:
    """Validate one data file: version 1, only the known categories, all present, plain lowercase words."""
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ScreenDataError("file") from exc
    if data.get("version") != 1 or not set(data) <= _TOP_KEYS:
        raise ScreenDataError("version")
    screens: dict[str, Screen] = {}
    for category in CATEGORIES:
        section = data.get(category)
        if not isinstance(section, dict) or not set(section) <= {"words", "stems"}:
            raise ScreenDataError(category)
        words = _strings(section.get("words", []), category)
        stems = _strings(section.get("stems", []), category)
        if not words and not stems:
            raise ScreenDataError(category)
        if any(len(stem) < 4 for stem in stems):
            raise ScreenDataError(category)
        screens[category] = Screen(words, stems)
    return screens


def load_screens(lang: str) -> dict[str, Screen]:
    if lang not in LANGUAGES:
        raise ScreenDataError(lang)
    try:
        raw = resources.files("feedhelm_mcp.autoreply").joinpath(f"data/screens_{lang}.toml").read_bytes()
    except OSError as exc:
        raise ScreenDataError(lang) from exc
    return parse_screens(raw)


def _dedupe(text: str) -> str:
    return _REPEATS.sub(r"\1", text)


@dataclass(frozen=True)
class _Compiled:
    plain: re.Pattern[str]  # whole words and phrases, and stems
    stretched: re.Pattern[str]  # the same on text where repeated letters are collapsed
    squashed: re.Pattern[str] | None  # long words without spaces, for spaced-out letters


def _alternation(words: list[str], stems: list[str]) -> str:
    parts = [re.escape(w) for w in sorted(set(words), key=len, reverse=True)]
    word_part = rf"(?:{'|'.join(parts)})(?!\w)" if parts else None
    stem_terms = "|".join(re.escape(s) for s in sorted(set(stems), key=len, reverse=True))
    stem_part = rf"(?:{stem_terms})\w*" if stems else None
    options = [p for p in (word_part, stem_part) if p]
    return r"(?<!\w)(?:" + "|".join(options) + ")"


def _compile(words: list[str], stems: list[str]) -> _Compiled:
    squashed_terms = {
        _NOT_ALNUM.sub("", term) for term in [*words, *stems] if len(_NOT_ALNUM.sub("", term)) >= SQUASH_MIN
    }
    squashed = re.compile("|".join(re.escape(t) for t in sorted(squashed_terms, key=len, reverse=True)))
    return _Compiled(
        re.compile(_alternation(words, stems)),
        re.compile(_alternation([_dedupe(w) for w in words], [_dedupe(s) for s in stems])),
        squashed if squashed_terms else None,
    )


_cache: dict[str, _Compiled] | None = None


def reset_cache() -> None:
    global _cache
    _cache = None


def _compiled() -> dict[str, _Compiled]:
    global _cache
    if _cache is None:
        merged: dict[str, tuple[list[str], list[str]]] = {c: ([], []) for c in CATEGORIES}
        for lang in LANGUAGES:
            for category, screen in load_screens(lang).items():
                merged[category][0].extend(screen.words)
                merged[category][1].extend(screen.stems)
        _cache = {c: _compile(*merged[c]) for c in CATEGORIES}
    return _cache


def _runs(text: str) -> list[str]:
    """Spaced-out letters joined into one string each (`s u i c i d e` becomes `suicide`)."""
    return [_NOT_ALNUM.sub("", run) for run in _RUN.findall(text)]


def _hits(compiled: _Compiled, base: str, leet: str) -> bool:
    for text in (base, leet):
        if compiled.plain.search(text) or compiled.stretched.search(_dedupe(text)):
            return True
    if compiled.squashed is not None:
        return any(compiled.squashed.search(run) for text in (base, leet) for run in _runs(text))
    return False


def check(normalized: str) -> NeedsHuman | None:
    """The first sensitive category the comment falls in, or None. `normalized` comes from `normalize`."""
    try:
        compiled = _compiled()
    except ScreenDataError:
        return NeedsHuman.SCREENS_UNAVAILABLE
    window = normalized[:SCREEN_WINDOW]
    base = fold(window)
    leet = base.translate(_LEET)
    for category in CATEGORIES:
        if category == "personal_data" and _PHONE.search(base):
            return NeedsHuman(category)
        if _hits(compiled[category], base, leet):
            return NeedsHuman(category)
    return None
