"""Read the person's rules file safely: no symlink, size cap, UTF-8 TOML, fail closed.

Every read decides fresh from the file on disk (a good file that is later edited into an
invalid one yields no rules, never the old ones). The only cache is keyed by the file's
modification time and size, so an unchanged file is not parsed again each tick.
"""

import contextlib
import hashlib
import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from feedhelm_mcp.autoreply.model import RULES_FILE_MAX_BYTES, RuleProblem
from feedhelm_mcp.autoreply.regex_subset import Probe
from feedhelm_mcp.autoreply.rules import Problem, RuleSet, load_rules

SHA_LENGTH: Final = 12

type Status = Literal["ok", "missing", "invalid"]

RULES_TEMPLATE_EN: Final = """\
# Comment autopilot rules (plain text, safe to edit).
# Lines that start with # are notes for you and are ignored.
# Nothing is ever sent unless a comment matches a rule below.
# Replies are fixed texts you write here. Do not put links, at signs or hash signs in them.
# The only placeholder allowed is {username}, filled with the commenter's name.
# If this file has any mistake, NO replies are sent until it is fixed.

version = 1

# ALWAYS ON, you cannot turn these off: comments about self-harm, threats, hate, sexual content,
# health/legal/money advice, politics or religion, personal data, WhatsApp or private-message requests,
# spam and impersonation, plus links, mentions of other accounts, emoji-only comments and your own
# account, are NEVER answered automatically. They wait for you in the inbox marked "needs a person".

# Your own extra words that also keep a comment away from automatic replies (left for you).
# never_reply_if = ["my ex", "lawsuit"]

# Set to true to reply ONLY when a rule below matches; everything else is left for you.
# only_reply_when = true

# Optional lists of Instagram usernames. deny: never answer. allow: if not empty, answer ONLY these.
# [people]
# deny = ["some_username"]
# allow = ["a_friendly_username"]

# Optional limits per person. The program cuts every number to a hard ceiling (2 per post, 3 per day,
# 7 per week, 10 per post in total, 168 hours), so a bigger number is simply cut.
# [limits]
# max_replies_per_person_per_post = 1
# max_replies_per_person_per_day = 1
# max_replies_per_person_per_week = 3
# max_replies_per_post = 5
# thread_cooldown_hours = 24

# Comments with these words are never answered automatically.
[[skip]]
id = "sensitive"
any = ["suicide", "kill myself", "abuse", "lawyer", "refund", "scam"]

# A harmless first rule: thank people who compliment the post.
[[rule]]
id = "thanks"
name = "Thank you"
any = ["thank you", "thanks", "love this", "great post"]
replies = ["Thank you, {username}! Glad you liked it.", "Thanks so much, {username}!"]
"""

RULES_TEMPLATE_PT: Final = """\
# Regras do piloto automatico de comentarios (texto simples, pode editar).
# Linhas que comecam com # sao anotacoes para voce e sao ignoradas.
# Nada e enviado se o comentario nao combinar com uma regra abaixo.
# As respostas sao textos fixos escritos aqui. Nao coloque links, arroba ou hashtag nelas.
# O unico marcador permitido e {username}, trocado pelo nome de quem comentou.
# Se este arquivo tiver qualquer erro, NENHUMA resposta e enviada ate voce corrigir.

version = 1

# SEMPRE LIGADO, voce nao consegue desligar: comentarios sobre automutilacao, ameacas, odio, conteudo
# sexual, conselho de saude/juridico/dinheiro, politica ou religiao, dados pessoais, pedidos de WhatsApp
# ou mensagem privada, spam e falsa identidade, alem de links, mencoes a outras contas, so emoji e a
# sua propria conta, NUNCA recebem resposta automatica. Eles esperam por voce na caixa de entrada, marcados
# "precisa de uma pessoa".

# Suas proprias palavras extras que tambem mantem um comentario longe das respostas automaticas.
# never_reply_if = ["meu ex", "processo"]

# Coloque true para responder SO quando uma regra abaixo combinar; o resto fica para voce.
# only_reply_when = true

# Listas opcionais de nomes de usuario do Instagram. deny: nunca responder.
# allow: se nao estiver vazia, responde SO estes.
# [people]
# deny = ["algum_usuario"]
# allow = ["um_usuario_amigo"]

# Limites opcionais por pessoa. O programa corta cada numero no teto fixo (2 por publicacao, 3 por dia,
# 7 por semana, 10 por publicacao no total, 168 horas), entao um numero maior e simplesmente cortado.
# [limits]
# max_replies_per_person_per_post = 1
# max_replies_per_person_per_day = 1
# max_replies_per_person_per_week = 3
# max_replies_per_post = 5
# thread_cooldown_hours = 24

# Comentarios com estas palavras nunca sao respondidos automaticamente.
[[skip]]
id = "sensitive"
any = ["suicidio", "me matar", "abuso", "advogado", "reembolso", "golpe"]

# Uma primeira regra inofensiva: agradecer quem elogia a publicacao.
[[rule]]
id = "thanks"
name = "Agradecimento"
any = ["obrigada", "obrigado", "amei", "adorei", "lindo post"]
replies = ["Obrigada, {username}! Que bom que voce gostou.", "Muito obrigada, {username}!"]
"""


@dataclass(frozen=True)
class RulesFileResult:
    status: Status
    rules: RuleSet | None
    problems: tuple[Problem, ...]
    sha: str | None = None


_BAD_FILE: Final = (Problem(RuleProblem.BAD_FILE),)


def _refused(status: Status = "invalid") -> RulesFileResult:
    return RulesFileResult(status, None, _BAD_FILE)


class RulesFileReader:
    """Holds the one-entry cache (mtime and size) for a rules file path."""

    def __init__(self, perf: Probe) -> None:
        self._perf = perf
        self._key: tuple[str, int, int] | None = None
        self._cached: RulesFileResult | None = None

    def read(self, path: Path) -> RulesFileResult:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return _refused("missing")
        except OSError:
            return _refused()
        try:
            return self._read_open(fd, path)
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

    def _read_open(self, fd: int, path: Path) -> RulesFileResult:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > RULES_FILE_MAX_BYTES:
            return _refused()
        key = (str(path), info.st_mtime_ns, info.st_size)
        if key == self._key and self._cached is not None:
            return self._cached
        try:
            raw = os.read(fd, RULES_FILE_MAX_BYTES + 1)
        except OSError:
            return _refused()
        result = self._parse(raw)
        self._key, self._cached = key, result
        return result

    def _parse(self, raw: bytes) -> RulesFileResult:
        if len(raw) > RULES_FILE_MAX_BYTES:
            return _refused()
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return _refused()
        loaded = load_rules(data, self._perf)
        sha = hashlib.sha256(raw).hexdigest()[:SHA_LENGTH]
        status: Status = "ok" if loaded.rules is not None else "invalid"
        return RulesFileResult(status, loaded.rules, loaded.problems, sha)
