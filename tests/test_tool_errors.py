"""Plain-language, localized tool errors: codes only, never Meta's message or exception text."""

import dataclasses
from typing import Any

import pytest
from pydantic import BaseModel

from feedhelm_mcp.graph.errors import HINT_TOKEN_MISSING, ErrorKind, GraphError
from feedhelm_mcp.i18n.catalog import KEY_PATTERN, t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.errors import INSTAGRAM_LOGIN_HOST, make_error_text, permission_name
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.spec import ToolSpec
from tests.mcp_harness import call_tool, result_json

FB = "graph.facebook.com"


class Out(BaseModel):
    ok: bool = True


async def _noop() -> Out:
    return Out()


def _spec(permission: str | None = None) -> ToolSpec:
    return ToolSpec("t", "T", describe("x"), _noop, permission=permission)


def _perm_error(**kw: Any) -> GraphError:
    base: dict[str, Any] = {
        "kind": ErrorKind.PERMISSION,
        "hint_key": "fix.permission_missing",
        "code": 10,
        "trace_id": "T1",
    }
    return GraphError(**{**base, **kw})


@pytest.mark.parametrize(
    "name",
    [
        "instagram_basic",
        "instagram_manage_comments",
        "instagram_manage_insights",
        "instagram_content_publish",
        "instagram_manage_messages",
    ],
)
def test_permission_name_mapping(name: str) -> None:
    assert permission_name(name, FB) == name
    assert permission_name(name, INSTAGRAM_LOGIN_HOST) == name.replace("instagram_", "instagram_business_", 1)


def test_messages_permission_maps_to_business_name() -> None:
    assert permission_name("instagram_manage_messages", "graph.instagram.com") == (
        "instagram_business_manage_messages"
    )
    assert permission_name("instagram_manage_messages", "graph.facebook.com") == "instagram_manage_messages"


def test_permission_name_unknown_passes_through() -> None:
    assert permission_name("pages_show_list", INSTAGRAM_LOGIN_HOST) == "pages_show_list"


def test_permission_error_en_names_permission_and_support_line() -> None:
    text = make_error_text("en", FB)(_spec("instagram_manage_insights"), _perm_error())
    assert "instagram_manage_insights" in text
    assert "code 10" in text
    assert "T1" in text


def test_permission_error_pt_br() -> None:
    text = make_error_text("pt-BR", FB)(_spec("instagram_manage_insights"), _perm_error())
    assert t("fix.permission_missing", "pt-BR", permission="instagram_manage_insights") in text
    assert "Detalhes para o suporte" in text


def test_permission_name_follows_login_type() -> None:
    text = make_error_text("en", INSTAGRAM_LOGIN_HOST)(_spec("instagram_manage_insights"), _perm_error())
    assert "instagram_business_manage_insights" in text


@pytest.mark.parametrize(("lang", "word"), [("en", "permission"), ("pt-BR", "uma permissão")])
def test_missing_permission_name_falls_back_to_generic_word(lang: Any, word: str) -> None:
    text = make_error_text(lang, FB)(_spec(None), _perm_error())
    assert f"({word})" in text
    assert "()" not in text


def _rate(minutes: int | None) -> GraphError:
    return GraphError(
        kind=ErrorKind.RATE_LIMITED, hint_key="fix.rate_limited", code=4, retry_after_minutes=minutes
    )


def test_rate_limited_minutes() -> None:
    fn = make_error_text("en", FB)
    assert "7 minutes" in fn(_spec(), _rate(7))
    assert "15 minutes" in fn(_spec(), _rate(None))


def test_meta_message_never_reaches_text(canary: str) -> None:
    err = _perm_error(meta_message=f"leaked {canary}")
    assert canary not in make_error_text("en", FB)(_spec(), err)


def test_local_token_missing_has_no_support_line() -> None:
    err = GraphError(kind=ErrorKind.TOKEN_MISSING, hint_key=HINT_TOKEN_MISSING, local=True)
    text = make_error_text("en", FB)(_spec(), err)
    assert text == t(HINT_TOKEN_MISSING, "en")
    assert "Details for support" not in text


def test_tool_problem_localized() -> None:
    text = make_error_text("pt-BR", FB)(_spec(), ToolProblem("tool.missing_ig_user_id"))
    assert text == t("tool.missing_ig_user_id", "pt-BR")


def test_unexpected_exception_shows_type_only(canary: str) -> None:
    text = make_error_text("en", FB)(_spec(), ValueError(f"boom {canary}"))
    assert "ValueError" in text
    assert canary not in text


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_no_raw_catalog_key_in_output(lang: Any) -> None:
    fn = make_error_text(lang, FB)
    outputs = [
        fn(_spec("instagram_basic"), _perm_error()),
        fn(_spec(), _rate(None)),
        fn(_spec(), ToolProblem("tool.missing_ig_user_id")),
        fn(_spec(), RuntimeError("x")),
    ]
    for text in outputs:
        assert not any(KEY_PATTERN.match(word.strip(".,()")) for word in text.split())


def _raising_server(exc: BaseException, error_text: Any, permission: str | None = None) -> Any:
    async def fail() -> Out:
        raise exc

    spec = dataclasses.replace(_spec(permission), name="fail", fn=fail)
    return build_server([spec], Redactor(), "0.1.0", error_text=error_text)


async def test_in_process_pt_br_permission_sentence() -> None:
    server = _raising_server(_perm_error(), make_error_text("pt-BR", FB), "instagram_manage_insights")
    result = await call_tool(server, "fail", {})
    assert result.is_error
    assert t("fix.permission_missing", "pt-BR", permission="instagram_manage_insights") in result_json(result)


async def test_in_process_without_error_text_keeps_safe_message(canary: str) -> None:
    server = _raising_server(ValueError("plain"), None)
    result = await call_tool(server, "fail", {})
    assert result.is_error
    assert "ValueError" in result_json(result)


def test_safety_problem_is_localized() -> None:
    from feedhelm_mcp.safety.problems import SafetyProblem

    for lang in ("en", "pt-BR"):
        text = make_error_text(lang, FB)(_spec(), SafetyProblem("write.not_enabled", capability="comments"))  # type: ignore[arg-type]
        assert text == t("write.not_enabled", lang, capability="comments")  # type: ignore[arg-type]
        assert "write.not_enabled" not in text and "comments" in text


def test_manage_contents_has_no_instagram_login_equivalent() -> None:
    assert permission_name("instagram_manage_contents", INSTAGRAM_LOGIN_HOST) == "instagram_manage_contents"
    assert permission_name("instagram_manage_contents", FB) == "instagram_manage_contents"


def test_refused_before_send_shows_its_own_text() -> None:
    from feedhelm_mcp.safety.problems import RefusedBeforeSend

    text = make_error_text("en", FB)(_spec(None), RefusedBeforeSend("fix.dm_window_closed"))
    assert text == t("fix.dm_window_closed", "en") and "Check Instagram" not in text
