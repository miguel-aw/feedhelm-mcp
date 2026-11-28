"""Terminal prompter: plain catalog text, bounded re-asks, never a secret.

Secrets are never asked here; the credentials command owns the hidden prompt. A closed
input (no terminal) raises PromptUnavailable instead of looping.
"""

import re
from collections.abc import Callable, Sequence
from typing import Final

from feedhelm_mcp.cli.prompt import PromptUnavailable
from feedhelm_mcp.i18n.catalog import Lang, t

MAX_ATTEMPTS: Final = 3
_YES = frozenset({"y", "yes", "s", "sim"})
_NO = frozenset({"n", "no", "nao", "não"})


class PromptGaveUp(Exception):
    """The person's answers never matched; the caller decides what to do."""


class TtyPrompter:
    def __init__(
        self, lang: Lang, input_fn: Callable[[str], str], output_fn: Callable[[str], object]
    ) -> None:
        self._lang = lang
        self._input = input_fn
        self._output = output_fn

    def _read(self, prompt: str = "> ") -> str:
        try:
            return self._input(prompt).strip()
        except EOFError:
            raise PromptUnavailable from None

    def _invalid(self) -> None:
        self._output(t("setup.prompt.invalid", self._lang))

    def ask_yes_no(self, question_key: str, default: bool) -> bool:
        hint = (
            ("[S/n]" if default else "[s/N]") if self._lang == "pt-BR" else ("[Y/n]" if default else "[y/N]")
        )
        self._output(f"{t(question_key, self._lang)} {hint}")
        for _ in range(MAX_ATTEMPTS):
            answer = self._read().lower()
            if not answer:
                return default
            if answer in _YES:
                return True
            if answer in _NO:
                return False
            self._invalid()
        return default

    def _choose(self, options: Sequence[str], default: str) -> str:
        for _ in range(MAX_ATTEMPTS):
            answer = self._read()
            if not answer:
                return default
            if answer in options:
                return answer
            if answer.isdecimal() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1]
            self._invalid()
        return default

    def _list_options(self, options: Sequence[str]) -> None:
        for number, option in enumerate(options, start=1):
            self._output(f"  {number}) {option}")
        self._output(t("setup.prompt.choose", self._lang))

    def ask_choice(self, question_key: str, options: Sequence[str], default: str) -> str:
        self._output(t(question_key, self._lang))
        self._list_options(options)
        return self._choose(options, default)

    def ask_choice_bilingual(self, question_key: str, options: Sequence[str], default: str) -> str:
        """Used before the language is known: the question is shown in both, pt-BR first."""
        self._output(t(question_key, "pt-BR"))
        self._output(t(question_key, "en"))
        for number, option in enumerate(options, start=1):
            self._output(f"  {number}) {option}")
        return self._choose(options, default)

    def ask_text(self, question_key: str, pattern: str, default: str) -> str:
        self._output(t(question_key, self._lang))
        for _ in range(MAX_ATTEMPTS):
            answer = self._read()
            if not answer and default:
                return default
            if re.fullmatch(pattern, answer):
                return answer
            self._invalid()
        raise PromptGaveUp

    def set_language(self, language: str) -> None:
        if language == "pt-BR":
            self._lang = "pt-BR"
        elif language == "en":
            self._lang = "en"

    def say(self, message_key: str, **fields: object) -> None:
        self._output(t(message_key, self._lang, **fields))

    def wait_enter(self, prompt_key: str) -> None:
        self._output(t(prompt_key, self._lang))
        self._read("")
