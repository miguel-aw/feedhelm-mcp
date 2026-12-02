"""server_status: what the server is, never the token itself."""

from collections.abc import Awaitable, Callable

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.config.settings import LoadedSettings
from feedhelm_mcp.credentials.keyring_hint import TOKEN_MISSING_NO_KEYRING, keyring_importable
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.spec import ToolSpec

SERVER_NAME = "feedhelm"

STATUS_DESCRIPTION = describe(
    "Reports the server version, Graph API version, approval mode, whether write tools "
    "are enabled and which, whether an access token is configured and which source it comes from "
    "(env, keychain or dotenv). The token itself is never shown. When publishing is enabled it also "
    "gives one line on the scheduled-post helper. When Meta signalled a possible restriction and every "
    "change is paused on purpose, changes_paused says so (reading still works). Changing which write "
    "tools are enabled needs a restart of the AI app. Set verbose to also list which source supplied "
    "each setting."
)


class ServerStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    graph_version: str
    graph_host: str
    approval_mode: str
    token_configured: bool
    token_source: str | None
    writes_enabled: bool
    write_capabilities: list[str]
    settings_sources: dict[str, str | bool] | None = None
    scheduler: str | None = None
    autoreply: str | None = None
    changes_paused: str | None = None
    hint: str | None = None


def status_specs(
    loaded: LoadedSettings,
    token_source: str | None,
    version: str,
    *,
    scheduler_line: Callable[[], Awaitable[str]] | None = None,
    autoreply_line: Callable[[], Awaitable[str | None]] | None = None,
    halt_notice: Callable[[], str | None] | None = None,
    lang: Lang = "en",
    keyring_ok: Callable[[], bool] = keyring_importable,
) -> list[ToolSpec]:
    settings = loaded.settings

    async def server_status(verbose: bool = False) -> ServerStatus:
        sources: dict[str, str | bool] | None = None
        if verbose:
            sources = dict(loaded.field_sources)
            sources["config_file_found"] = loaded.config_file_found
            sources["env_file_found"] = loaded.env_file_found
        scheduler = None
        if scheduler_line is not None and "publish" in settings.write_capabilities:
            scheduler = await scheduler_line()
        autoreply = await autoreply_line() if autoreply_line is not None else None
        return ServerStatus(
            name=SERVER_NAME,
            version=version,
            graph_version=settings.graph_version,
            graph_host=settings.graph_host,
            approval_mode=settings.approval_mode,
            token_configured=token_source is not None,
            token_source=token_source,
            writes_enabled=bool(settings.write_capabilities),
            write_capabilities=list(settings.write_capabilities),
            settings_sources=sources,
            scheduler=scheduler,
            autoreply=autoreply,
            changes_paused=halt_notice() if halt_notice is not None else None,
            hint=t(TOKEN_MISSING_NO_KEYRING, lang) if token_source is None and not keyring_ok() else None,
        )

    return [
        ToolSpec(
            name="server_status",
            title="Server status",
            description=STATUS_DESCRIPTION,
            fn=server_status,
            read_only=True,
            destructive=False,
            idempotent=True,
            open_world=False,
        )
    ]
