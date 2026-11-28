"""Language detection table for the setup flow (pure, injected environment)."""

import pytest

from feedhelm_mcp.i18n.language import resolve_language


def _none() -> tuple[str | None, str | None]:
    return (None, None)


def _pt() -> tuple[str | None, str | None]:
    return ("pt_BR", "UTF-8")


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"LANG": "pt_BR.UTF-8"}, "pt-BR"),
        ({"LANG": "pt-BR"}, "pt-BR"),
        ({"LANG": "pt_PT"}, "pt-BR"),
        ({"LANG": "en_US.UTF-8"}, "en"),
        ({"LANG": "C"}, "en"),
        ({"LANG": "POSIX"}, "en"),
        ({"LANGUAGE": "pt:en"}, "pt-BR"),
        ({"LC_ALL": "en_US.UTF-8", "LANG": "pt_BR.UTF-8"}, "en"),
    ],
)
def test_detection_from_environment(environ: dict[str, str], expected: str) -> None:
    assert resolve_language("auto", environ, _none) == expected


def test_empty_environment_falls_back_to_locale() -> None:
    assert resolve_language("auto", {}, _pt) == "pt-BR"
    assert resolve_language("auto", {"LANG": ""}, _pt) == "pt-BR"
    assert resolve_language("auto", {}, _none) == "en"


def test_getlocale_value_error_falls_back_to_english() -> None:
    def boom() -> tuple[str | None, str | None]:
        raise ValueError("bad locale")

    assert resolve_language("auto", {}, boom) == "en"


def test_explicit_setting_beats_environment() -> None:
    assert resolve_language("en", {"LANG": "pt_BR.UTF-8"}, _pt) == "en"
    assert resolve_language("pt-BR", {"LANG": "en_US.UTF-8"}, _none) == "pt-BR"
