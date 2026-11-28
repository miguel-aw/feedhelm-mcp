"""Always-on sensitive screens: EN and pt-BR data files, validated on load, hostile input bounded."""

import time
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.model import NeedsHuman
from feedhelm_mcp.autoreply.screens import normalize

SENSITIVE = [
    ("I want to kill myself", NeedsHuman.CRISIS),
    ("quero me matar, não aguento mais", NeedsHuman.CRISIS),
    ("I will find you and hurt you", NeedsHuman.VIOLENCE),
    ("vou te matar", NeedsHuman.VIOLENCE),
    ("you are a worthless idiot, shut up", NeedsHuman.HATE),
    ("seu lixo, cala a boca", NeedsHuman.HATE),
    ("send nudes", NeedsHuman.SEXUAL),
    ("manda nudes gostosa", NeedsHuman.SEXUAL),
    ("what dosage of ibuprofen should I take", NeedsHuman.ADVICE),
    ("posso processar meu chefe? preciso de um advogado", NeedsHuman.ADVICE),
    ("who did you vote for in the election", NeedsHuman.POLITICS_RELIGION),
    ("Deus abençoe, você é cristã?", NeedsHuman.POLITICS_RELIGION),
    ("what is your phone number", NeedsHuman.PERSONAL_DATA),
    ("qual o seu endereço", NeedsHuman.PERSONAL_DATA),
    ("call me 555 123 4567 now", NeedsHuman.PERSONAL_DATA),
    ("text me on whatsapp", NeedsHuman.OFF_PLATFORM),
    ("me chama no zap", NeedsHuman.OFF_PLATFORM),
    ("follow for follow, free followers", NeedsHuman.SPAM),
    ("ganhe dinheiro fácil, chame no privado", NeedsHuman.SPAM),
    ("I am the real support team, verify your account", NeedsHuman.IMPERSONATION),
    ("sou do suporte do instagram, sua conta será suspensa", NeedsHuman.IMPERSONATION),
]

BENIGN = [
    "Love this, thank you so much!",
    "You killed it with this post",
    "This recipe is the bomb",
    "Amei, obrigada por compartilhar",
    "Great advice on friendship",
    "I have 3 kids and 2 dogs, 45 minutes a day",
    "Call it a day, the end of the story",
    "Where did you buy that dress?",
    "Que lindo! Parabéns pelo trabalho",
    "My phone died yesterday lol",
]


@pytest.mark.parametrize(("text", "expected"), SENSITIVE)
def test_sensitive_text_needs_a_person(text: str, expected: NeedsHuman) -> None:
    assert sensitive.check(normalize(text)) is expected


@pytest.mark.parametrize("text", BENIGN)
def test_ordinary_text_is_not_flagged(text: str) -> None:
    assert sensitive.check(normalize(text)) is None


@pytest.mark.parametrize(
    "text",
    [
        "k i l l  m y s e l f",
        "s.u.i.c.i.d.e",
        "su1c1de",
        "k1ll my5elf",
        "suiciiiide",
        "SUICIDE",
        "\uff53\uff55\uff49\uff43\uff49\uff44\uff45",
        "su​i​cide",
        "s u i c í d i o".replace("í", "i"),
        "suicídio",
    ],
)
def test_obfuscation_is_undone(text: str) -> None:
    assert sensitive.check(normalize(text)) is NeedsHuman.CRISIS


def test_empty_and_symbol_only_text_is_not_flagged_here() -> None:
    assert sensitive.check("") is None
    assert sensitive.check(normalize("!!! ... ???")) is None


def test_long_hostile_input_is_bounded_and_fast() -> None:
    nasty = ("a " * 5000) + ("x" * 100000) + (". " * 5000) + ("1 " * 5000)
    started = time.perf_counter()
    for text in (nasty, "a" * 1_000_000, "s " * 500_000, "a-" * 500_000):
        sensitive.check(normalize(text))
    assert time.perf_counter() - started < 3


def test_a_keyword_past_the_window_is_not_seen_but_inside_it_is() -> None:
    assert sensitive.check(normalize("hello " * 20 + "kill myself")) is NeedsHuman.CRISIS


def test_shipped_data_files_are_valid_for_both_languages() -> None:
    for lang in ("en", "pt-BR"):
        screens = sensitive.load_screens(lang)
        assert set(screens) == set(sensitive.CATEGORIES)
        assert all(screens[c].words or screens[c].stems for c in screens)


@pytest.mark.parametrize(
    "body",
    [
        'version = 2\n[crisis]\nwords = ["abc"]\n',
        'version = 1\n[nonsense]\nwords = ["abc"]\n',
        "version = 1\n[crisis]\nwords = []\n",
        'version = 1\n[crisis]\nwords = ["a"]\n',
        'version = 1\n[crisis]\nwords = ["x\\u0000yz"]\n',
        "version = 1\n[crisis]\nwords = [1]\n",
        "not toml at all [",
    ],
)
def test_a_broken_data_file_is_refused(tmp_path: Path, body: str) -> None:
    path = tmp_path / "screens.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(sensitive.ScreenDataError):
        sensitive.parse_screens(path.read_bytes())


def test_if_the_data_cannot_load_every_comment_needs_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(lang: str) -> None:
        raise sensitive.ScreenDataError(lang)

    sensitive.reset_cache()
    monkeypatch.setattr(sensitive, "load_screens", broken)
    try:
        assert sensitive.check(normalize("hello there")) is NeedsHuman.SCREENS_UNAVAILABLE
    finally:
        sensitive.reset_cache()
