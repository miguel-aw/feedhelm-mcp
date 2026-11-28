"""get_write_limits: what cannot be changed or undone after publishing, stated honestly. Local only."""

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.limits import CAPABILITY_LIMITS
from feedhelm_mcp.safety.verified import VERIFIED_MATRIX
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.errors import INSTAGRAM_LOGIN_HOST
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

LIMITS_DESCRIPTION = describe(
    "Lists what Instagram does not allow after a post is published (for example editing the caption, "
    "replacing the media or deleting one carousel image), what may fail depending on how the account "
    "is connected, and what is possible. It also says which login path the account uses. Use it "
    "before promising the person that a change can be undone. Answers from built-in notes; nothing "
    "is sent to Instagram. It also lists which tools were tried live, on which login path and with "
    "what result (the verified matrix)."
)


class LimitView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    capability: str
    supported: str
    confidence: str
    note: str


class VerifiedView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    live_tested: bool
    date: str | None
    login_path: str | None
    outcome: str
    note: str | None


class WriteLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    login_path: str
    limits: list[LimitView]
    verified: list[VerifiedView]
    summary: str


def limits_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def get_write_limits() -> WriteLimits:
        views = [
            LimitView(
                key=item.key,
                capability=item.capability,
                supported=item.supported,
                confidence=item.confidence,
                note=t(item.note_key, rt.lang),
            )
            for item in CAPABILITY_LIMITS
        ]
        verified = [
            VerifiedView(
                tool=row.tool,
                live_tested=row.live_tested,
                date=row.date,
                login_path=row.login_path,
                outcome=row.outcome,
                note=t(row.note_key, rt.lang) if row.note_key else None,
            )
            for row in VERIFIED_MATRIX
        ]
        login = "instagram_login" if rt.settings.graph_host == INSTAGRAM_LOGIN_HOST else "facebook_login"
        return WriteLimits(
            login_path=login,
            limits=views,
            verified=verified,
            summary=t("limits.summary", rt.lang, count=len(views)),
        )

    return [
        ToolSpec(
            name="get_write_limits",
            title=title("What cannot be undone after publishing"),
            description=LIMITS_DESCRIPTION,
            fn=get_write_limits,
            open_world=False,
        )
    ]
