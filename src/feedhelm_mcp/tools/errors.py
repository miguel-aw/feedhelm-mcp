"""Plain-language tool errors in EN or pt-BR: what to do, plus codes and trace id only.

Meta's own message and exception text never reach the model; core layers carry catalog keys
and only this shell layer turns them into words.
"""

from collections.abc import Callable
from typing import Final

from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.spec import ToolSpec

INSTAGRAM_LOGIN_HOST: Final = "graph.instagram.com"
DEFAULT_RATE_LIMIT_MINUTES: Final = 15

# Facebook Login names; the Instagram Login path prefixes the product word "business".
_FB_TO_INSTAGRAM_LOGIN: Final[dict[str, str]] = {
    "instagram_basic": "instagram_business_basic",
    "instagram_manage_comments": "instagram_business_manage_comments",
    "instagram_manage_insights": "instagram_business_manage_insights",
    "instagram_manage_messages": "instagram_business_manage_messages",
    "instagram_content_publish": "instagram_business_content_publish",
    # instagram_manage_contents (media delete) has no Instagram Login equivalent: left unmapped on purpose.
}


def permission_name(fb_name: str, graph_host: str) -> str:
    if graph_host == INSTAGRAM_LOGIN_HOST:
        return _FB_TO_INSTAGRAM_LOGIN.get(fb_name, fb_name)
    return fb_name


def make_error_text(lang: Lang, graph_host: str) -> Callable[[ToolSpec, BaseException], str]:
    def graph_text(spec: ToolSpec, err: GraphError) -> str:
        permission = (
            permission_name(spec.permission, graph_host)
            if spec.permission
            else t("tool.permission_generic", lang)
        )
        minutes = err.retry_after_minutes or DEFAULT_RATE_LIMIT_MINUTES
        text = t(err.hint_key, lang, permission=permission, minutes=minutes)
        if err.local:
            return text
        return f"{text}\n{t('common.support_details', lang, details=err.support_details())}"

    def error_text(spec: ToolSpec, exc: BaseException) -> str:
        if isinstance(exc, GraphError):
            return graph_text(spec, exc)
        if isinstance(exc, ToolProblem | SafetyProblem):
            return t(exc.key, lang, **exc.fields)
        return t("tool.unexpected", lang, kind=type(exc).__name__)

    return error_text
