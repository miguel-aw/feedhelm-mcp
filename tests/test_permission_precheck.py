"""Permission pre-check: pure map, scope cache, dry-run warning, doctor check."""

import json
import os
import stat
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.permissions import (
    TOOL_REQUIREMENTS,
    missing_for_capability,
    permission_name,
    preview_warning,
    required_permission,
)
from feedhelm_mcp.safety.scope_cache import (
    CACHE_FILE_NAME,
    MAX_AGE_SECONDS,
    granted_if_fresh,
    read_scope_cache,
    write_scope_cache,
)
from feedhelm_mcp.services.doctor import CheckStatus, check_write_permissions

FB = "graph.facebook.com"
IG = "graph.instagram.com"


def test_mapping_per_host() -> None:
    assert required_permission("delete_media", FB) == "instagram_manage_contents"
    assert required_permission("publish_image", FB) == "instagram_content_publish"
    assert required_permission("schedule_post", IG) == "instagram_business_content_publish"
    assert required_permission("send_dm_reply", FB) == "instagram_manage_messages"
    assert required_permission("get_media_insights", FB) == "instagram_manage_insights"
    assert required_permission("cancel_scheduled", FB) is None
    assert permission_name("manage_comments", FB) == "instagram_manage_comments"


def test_only_delete_media_is_marked_verified() -> None:
    assert [k for k, v in TOOL_REQUIREMENTS.items() if v.verified] == ["delete_media"]


def test_warning_missing_unknown_and_ok() -> None:
    held = frozenset({"instagram_basic", "instagram_content_publish"})
    assert preview_warning("delete_media", FB, held) == (
        "perm.warn_missing",
        {"permission": "instagram_manage_contents"},
    )
    assert preview_warning("publish_image", FB, held) is None
    assert preview_warning("delete_media", FB, None) == ("perm.warn_unknown", {})
    assert preview_warning("cancel_scheduled", FB, None) is None


def test_warning_text_is_plain_in_both_languages() -> None:
    for lang in ("en", "pt-BR"):
        assert "instagram_manage_contents" in t(
            "write.dry_run_perm_missing", lang, permission="instagram_manage_contents"
        )
        assert "feedhelm doctor" in t("write.dry_run_perm_unknown", lang)


def test_cache_roundtrip_mode_and_no_token(tmp_path: Path) -> None:
    write_scope_cache(tmp_path / "state", ["instagram_basic", "b"], 1000.0)
    path = tmp_path / "state" / CACHE_FILE_NAME
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert set(json.loads(path.read_text())) == {"scopes", "checked_at"}
    cache = read_scope_cache(tmp_path / "state")
    assert cache is not None and cache.scopes == frozenset({"instagram_basic", "b"})
    assert granted_if_fresh(cache, 1000.0 + MAX_AGE_SECONDS) == cache.scopes
    assert granted_if_fresh(cache, 1000.0 + MAX_AGE_SECONDS + 1) is None
    assert granted_if_fresh(None, 5.0) is None


def test_cache_missing_or_garbage_is_unknown(tmp_path: Path) -> None:
    assert read_scope_cache(tmp_path) is None
    (tmp_path / CACHE_FILE_NAME).write_text("{not json")
    assert read_scope_cache(tmp_path) is None


def test_missing_for_capability() -> None:
    held = frozenset({"instagram_manage_comments"})
    assert missing_for_capability("comments", FB, held) is None
    assert missing_for_capability("delete", FB, held) == "instagram_manage_contents"


def test_doctor_write_permissions() -> None:
    off = Settings()
    assert check_write_permissions(off, None).status is CheckStatus.SKIP
    assert check_write_permissions(off, all_write_scopes()).status is CheckStatus.SKIP
    listed = check_write_permissions(off, ["x"])  # features off, token lacks them: say so, as info
    assert listed.status is CheckStatus.INFO and listed.message_key == "doctor.write_permissions.off_missing"
    assert "instagram_manage_contents" in str(listed.fields["missing_write"])
    on = Settings(write_capabilities=["publish", "delete"])
    assert check_write_permissions(on, None).message_key == "doctor.write_permissions.unknown"
    bad = check_write_permissions(on, ["instagram_content_publish"])
    assert bad.status is CheckStatus.WARN
    assert bad.fields["missing_write"] == "instagram_manage_contents"
    assert bad.fix_key == "doctor.fix.write_permissions"
    ok = check_write_permissions(on, ["instagram_content_publish", "instagram_manage_contents"])
    assert ok.status is CheckStatus.PASS


async def test_guard_dry_run_carries_the_warning_and_real_run_does_not(tmp_path: Path) -> None:
    from typing import Any

    from feedhelm_mcp.redact.redactor import Redactor
    from feedhelm_mcp.safety.models import Preview, WriteRequest
    from feedhelm_mcp.tools.write_result import to_write_result
    from tests.test_safety_taint import (
        FakeWallClock,  # type: ignore[attr-defined]
        _ctx,
        _guard,
    )

    clock = FakeWallClock()
    guard, _ = _guard(tmp_path, _ctx(Redactor(), clock), clock)
    guard._permission_warning = lambda tool: preview_warning(tool, FB, frozenset())

    async def preview(_: Any) -> Preview:
        return Preview(summary_key="write.dry_run")

    async def execute(_: Any) -> str:
        return "1"

    req = WriteRequest(tool="reply_to_comment", capability="comments", args={"n": 1})
    shown = await guard.run(
        req, preview=preview, execute=execute, dry_run=True, confirm_token=None, idempotency_key=None
    )
    assert shown.message_key == "write.dry_run_perm_missing"
    assert "instagram_manage_comments" in to_write_result(shown, "en").message
    assert "instagram_manage_comments" in to_write_result(shown, "pt-BR").message
    done = await guard.run(
        req, preview=preview, execute=execute, dry_run=False, confirm_token=None, idempotency_key=None
    )
    assert done.message_key == "write.done"


def all_write_scopes() -> list[str]:
    return [
        "instagram_basic",
        "instagram_content_publish",
        "instagram_manage_comments",
        "instagram_manage_contents",
        "instagram_manage_messages",
    ]
