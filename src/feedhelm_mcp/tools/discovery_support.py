"""Shared checks for the tools that read other accounts' data."""

from typing import Annotated, Final

from pydantic import Field

from feedhelm_mcp.services.foreign_media import FOREIGN_PAGE_DEFAULT, FOREIGN_PAGE_MAX
from feedhelm_mcp.services.media import FACEBOOK_LOGIN_HOST
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime

ForeignPageSize = Annotated[int, Field(ge=1, le=FOREIGN_PAGE_MAX, description="Items per page")]
FOREIGN_PAGE_START: Final = FOREIGN_PAGE_DEFAULT


def require_facebook_login(rt: ReadRuntime) -> None:
    """These Meta pages describe Facebook Login (and Unified Login on the same host) only."""
    if rt.settings.graph_host != FACEBOOK_LOGIN_HOST:
        raise ToolProblem("tool.discovery.facebook_login_only")
