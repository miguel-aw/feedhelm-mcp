"""publish_image_file and publish_carousel_file: local JPEGs through the person's bucket, fakes only."""

import json
import re
import sqlite3
from pathlib import Path

import httpx
import pytest
import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.redact.redactor import REDACTED
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.store import SAFETY_DB_NAME
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import BUCKET_VALUES, HeadRecorder, bucket_env, make_ports
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

MID = "17920000001"
CHILDREN = ["17910000001", "17910000002"]
PARENT = "17910000003"
SINGLE = "17910000009"
NAME = "my-private-photo.jpg"
CAPTION = "A photo from my laptop"
SIZE = 4096
KEY_RE = re.compile(r"^feedhelm/[0-9a-f]{32}\.jpg$")


def _jpeg(fill: int = 0) -> bytes:
    return b"\xff\xd8\xff\xe0" + bytes([fill]) * (SIZE - 4)


def _write(path: Path, content: bytes) -> None:
    path.write_bytes(content)


@pytest.fixture
def home() -> Path:
    return Path.home()


@pytest.fixture
def photo(home: Path) -> Path:
    path = home / NAME
    path.write_bytes(_jpeg(1))
    return path


@pytest.fixture
def photos(home: Path) -> list[Path]:
    paths = [home / f"slide-{i}.jpeg" for i in range(3)]
    for i, path in enumerate(paths):
        path.write_bytes(_jpeg(i + 1))
    return paths


def _rig(canary: str, home: Path, **kw: object):
    store = FakeObjectStore()
    head = HeadRecorder(length=SIZE, content_type="image/jpeg")
    ports = make_ports(store, home, head, env=kw.pop("env", None), extra_installed=kw.pop("extra", True))  # type: ignore[arg-type]
    return PublishToolRig(canary, ports, **kw), store, head


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


def _single_happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [SINGLE])
    status_route(router, SINGLE, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION)
    return create, publish


def _carousel_happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [*CHILDREN, PARENT])
    status_route(router, PARENT, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION)
    return create, publish


def _image_args(path: Path, **extra: object) -> dict[str, object]:
    return {"file_path": str(path), "caption": CAPTION, "is_ai_generated": True, **extra}


def _carousel_args(paths: list[Path], **extra: object) -> dict[str, object]:
    return {"file_paths": [str(p) for p in paths], "caption": CAPTION, "is_ai_generated": True, **extra}


async def test_tools_are_listed_only_with_the_capability_and_labelled(canary: str, home: Path) -> None:
    rig, *_ = _rig(canary, home)
    off, *_ = _rig(canary, home, write_capabilities=[])
    tools = {t_.name: t_ for t_ in await rig.tools()}
    off_names = {t_.name for t_ in await off.tools()}
    for name in ("publish_image_file", "publish_carousel_file"):
        assert name in tools and name not in off_names
        assert EXPERIMENTAL_TITLE not in (tools[name].title or "")
        assert EXPERIMENTAL not in (tools[name].description or "")
        assert "default" not in tools[name].input_schema["properties"]["is_ai_generated"]
        assert "is_ai_generated" in tools[name].input_schema["required"]
    carousel = tools["publish_carousel_file"].input_schema["properties"]["file_paths"]
    assert carousel["minItems"] == 2 and carousel["maxItems"] == 10
    assert carousel["items"]["maxLength"] == 1024


async def test_bucket_not_configured_touches_nothing(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    rig, store, head = _rig(canary, home, env={})
    for name, args in (
        ("publish_image_file", _image_args(photo)),
        ("publish_carousel_file", _carousel_args([photo, photo])),
    ):
        result = await rig.call(name, args)
        assert result.is_error and t("publish.bucket_not_configured", "en") in text_of(result)
    assert not fake_graph.calls and store.puts == [] and head.requests == []


async def test_missing_s3_extra_is_a_plain_refusal(canary: str, home: Path, photo: Path) -> None:
    rig, *_ = _rig(canary, home, extra=False)
    result = await rig.call("publish_image_file", _image_args(photo))
    assert result.is_error and t("publish.s3_extra_missing", "en") in text_of(result)


async def test_image_happy_path_uploads_checks_and_publishes_once(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _single_happy(fake_graph)
    rig, store, head = _rig(canary, home)
    out = data(await rig.call("publish_image_file", _image_args(photo, alt_text="A calm lake")))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert len(store.puts) == 1
    put = store.puts[0]
    assert KEY_RE.match(put.key) and put.content_type == "image/jpeg" and put.size == SIZE
    assert NAME not in put.key
    assert len(head.requests) == 1 and head.requests[0].method == "HEAD"
    body = _form(create)
    assert body["is_ai_generated"] == "true" and body["alt_text"] == "A+calm+lake"
    assert body["image_url"] == "https%3A%2F%2Fmedia.example.test%2Fpub%2F" + put.key.replace("/", "%2F")
    assert "media_type" not in body and create.call_count == 1 and publish.call_count == 1
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.kind == "image_file" and job.object_key == put.key
    assert store.deletes == [put.key]  # delete-after-publish is on by default
    assert job.state == "done"


async def test_cleanup_can_be_turned_off(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    _single_happy(fake_graph)
    rig, store, _ = _rig(canary, home, media_delete_after_publish=False)
    out = data(await rig.call("publish_image_file", _image_args(photo)))
    assert out["status"] == "done" and store.deletes == []
    assert t("publish.bucket_file_kept", "en") in out["warnings"]


async def test_image_dry_run_shows_facts_and_destination_and_uploads_nothing(
    canary: str, home: Path, photo: Path, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph, usage=3, total=50)
    rig, store, head = _rig(canary, home)
    out = data(await rig.call("publish_image_file", _image_args(photo, dry_run=True)))
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run"
    assert fields["file_type"] == "JPEG" and fields["size"] == "4.0 KB"
    assert fields["bucket_label"] == "your bucket"
    assert fields["key_pattern"] == "feedhelm/<random name chosen at upload>.jpg"
    assert fields["public_url"] == f"{REDACTED}/feedhelm/<random name chosen at upload>.jpg"
    assert fields["is_ai_generated"] is True and fields["quota_used"] == 3
    assert NAME not in json.dumps(out)
    assert store.puts == [] and head.requests == [] and get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("case", ["missing", "outside", "png", "not_a_jpeg", "too_big", "folder"])
async def test_file_problems_are_plain_and_never_echo_the_path(
    canary: str, home: Path, tmp_path: Path, case: str
) -> None:
    outside = tmp_path / "elsewhere-folder"
    outside.mkdir()
    (outside / "o.jpg").write_bytes(_jpeg())
    (home / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    (home / "lies.jpg").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    (home / "huge.jpg").write_bytes(b"\xff\xd8\xff" + b"\0" * (8 * 1024**2 + 1))
    (home / "adir.jpg").mkdir()
    path = {
        "missing": home / "gone.jpg",
        "outside": outside / "o.jpg",
        "png": home / "x.png",
        "not_a_jpeg": home / "lies.jpg",
        "too_big": home / "huge.jpg",
        "folder": home / "adir.jpg",
    }[case]
    key = {
        "missing": "publish.image_not_found",
        "outside": "publish.image_outside_allowed",
        "png": "publish.image_not_jpeg",
        "not_a_jpeg": "publish.image_not_jpeg",
        "too_big": "publish.image_too_big",
        "folder": "publish.image_not_regular",
    }[case]
    rig, store, _ = _rig(canary, home)
    result = await rig.call("publish_image_file", _image_args(path))
    text = text_of(result)
    assert result.is_error and t(key, "en") in text
    assert "elsewhere-folder" not in text and str(home) not in text and store.puts == []


async def test_symlink_that_escapes_the_allowed_folder_is_refused(
    canary: str, home: Path, tmp_path: Path
) -> None:
    secret = tmp_path / "outside-secret.jpg"
    secret.write_bytes(_jpeg())
    link = home / "innocent-looking.jpg"
    link.symlink_to(secret)
    rig, store, _ = _rig(canary, home)
    result = await rig.call("publish_image_file", _image_args(link))
    assert result.is_error and t("publish.image_outside_allowed", "en") in text_of(result)
    assert store.puts == []


async def test_only_the_allowed_folders_setting_is_honoured(
    canary: str, home: Path, photo: Path, tmp_path: Path
) -> None:
    allowed = tmp_path / "only-here"
    allowed.mkdir()
    rig, store, _ = _rig(canary, home, local_media_dirs=[str(allowed)])
    result = await rig.call("publish_image_file", _image_args(photo))
    assert result.is_error and t("publish.image_outside_allowed", "en") in text_of(result)
    assert store.puts == []


async def test_public_check_failure_stops_before_any_container(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [SINGLE])
    rig, store, head = _rig(canary, home)
    head.status = 404
    out = data(await rig.call("publish_image_file", _image_args(photo)))
    assert out["status"] == "failed" and t("publish.bucket_leftover_note", "en") in out["message"]
    assert create.call_count == 0 and len(store.puts) == 1


async def test_a_video_content_type_on_the_public_url_is_refused_for_a_picture(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [SINGLE])
    rig, _, head = _rig(canary, home)
    head.content_type = "video/mp4"
    out = data(await rig.call("publish_image_file", _image_args(photo)))
    assert out["status"] == "failed" and create.call_count == 0


async def test_repeating_the_same_file_is_a_duplicate(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _single_happy(fake_graph)
    rig, store, _ = _rig(canary, home)
    first = data(await rig.call("publish_image_file", _image_args(photo)))
    second = data(await rig.call("publish_image_file", _image_args(photo)))
    assert first["status"] == "done" and second["status"] == "duplicate"
    assert len(store.puts) == 1 and create.call_count == 1 and publish.call_count == 1


async def test_confirm_mode_token_is_bound_to_the_file_content(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _single_happy(fake_graph)
    rig, store, _ = _rig(canary, home, approval_mode="confirm")
    pending = data(await rig.call("publish_image_file", _image_args(photo)))
    assert pending["status"] == "approval_required" and store.puts == []
    token = rig.token_for(pending["pending_id"])
    _write(photo, _jpeg(9))  # same size, other content
    rejected = await rig.call("publish_image_file", {**_image_args(photo), "confirm_token": token})
    assert store.puts == [] and create.call_count == 0 and publish.call_count == 0
    assert rejected.is_error or data(rejected)["status"] != "done"
    _write(photo, _jpeg(1))
    done = data(await rig.call("publish_image_file", {**_image_args(photo), "confirm_token": token}))
    assert done["status"] == "done" and len(store.puts) == 1


async def test_a_file_that_changes_after_hashing_is_refused_before_any_upload(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [SINGLE])
    store = FakeObjectStore()
    head = HeadRecorder(length=SIZE, content_type="image/jpeg")
    ports = make_ports(store, home, head)

    def swap(config: object) -> FakeObjectStore:
        _write(photo, _jpeg(7))
        return store

    ports = type(ports)(
        load_bucket=ports.load_bucket,
        store_factory=swap,
        extra_installed=ports.extra_installed,
        home=ports.home,
        head_transport=ports.head_transport,
    )
    rig = PublishToolRig(canary, ports)
    out = data(await rig.call("publish_image_file", _image_args(photo)))
    assert out["status"] == "failed" and t("publish.file_changed", "en") in out["message"]
    assert store.puts == [] and create.call_count == 0


async def test_upload_failure_fails_the_job_without_a_container(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [SINGLE])
    rig, store, head = _rig(canary, home)
    store.fail_put = True
    out = data(await rig.call("publish_image_file", _image_args(photo)))
    assert out["status"] == "failed" and t("publish.bucket_upload_failed", "en") in out["message"]
    assert create.call_count == 0 and head.requests == []


# -- carousel --------------------------------------------------------------------------------


async def test_carousel_uploads_every_picture_and_flags_only_the_parent(
    canary: str, home: Path, photos: list[Path], fake_graph: respx.MockRouter
) -> None:
    create, publish = _carousel_happy(fake_graph)
    rig, store, head = _rig(canary, home)
    out = data(await rig.call("publish_carousel_file", _carousel_args(photos[:2])))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert len(store.puts) == 2 and len(head.requests) == 2 and all(KEY_RE.match(p.key) for p in store.puts)
    assert create.call_count == 3 and publish.call_count == 1
    for index, put in enumerate(store.puts):
        child = _form(create, index)
        assert child["is_carousel_item"] == "true" and "is_ai_generated" not in child
        assert "caption" not in child
        assert child["image_url"].endswith(put.key.replace("/", "%2F"))
    parent = _form(create, 2)
    assert parent["media_type"] == "CAROUSEL" and parent["is_ai_generated"] == "true"
    assert parent["children"] == "%2C".join(CHILDREN)
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.kind == "carousel_file" and job.state == "done"
    assert sorted(store.deletes) == sorted(p.key for p in store.puts)


async def test_carousel_dry_run_lists_positions_not_names(
    canary: str, home: Path, photos: list[Path], get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph)
    rig, store, _ = _rig(canary, home)
    out = data(await rig.call("publish_carousel_file", _carousel_args(photos, dry_run=True)))
    fields = out["preview"]["fields"]
    assert fields["item_count"] == 3 and [f["position"] for f in fields["files"]] == [1, 2, 3]
    assert all(f["file_type"] == "JPEG" for f in fields["files"])
    assert "slide-" not in json.dumps(out) and store.puts == []


@pytest.mark.parametrize("count", [1, 11])
async def test_carousel_count_limits(
    canary: str, home: Path, count: int, fake_graph: respx.MockRouter
) -> None:
    rig, store, _ = _rig(canary, home)
    result = await rig.call(
        "publish_carousel_file", {"file_paths": [str(home / "a.jpg")] * count, "is_ai_generated": True}
    )
    assert result.is_error and not fake_graph.calls and store.puts == []


async def test_carousel_names_the_position_of_a_bad_file(canary: str, home: Path, photos: list[Path]) -> None:
    (home / "bad.png").write_bytes(b"\x89PNG" + b"\0" * 32)
    rig, store, _ = _rig(canary, home)
    result = await rig.call("publish_carousel_file", _carousel_args([photos[0], home / "bad.png"]))
    text = text_of(result)
    assert result.is_error and "Item 2" in text and t("publish.image_not_jpeg", "en") in text
    assert "bad.png" not in text and store.puts == []


class _FailsSecondHead(HeadRecorder):
    """The public check passes for the first picture and answers 404 for the second."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.status = 404 if len(self.requests) >= 1 else 200
        return super().__call__(request)


async def test_carousel_failure_on_a_later_file_removes_the_earlier_upload(
    canary: str, home: Path, photos: list[Path], fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [*CHILDREN, PARENT])
    store = FakeObjectStore()
    head = _FailsSecondHead(length=SIZE, content_type="image/jpeg")
    rig = PublishToolRig(canary, make_ports(store, home, head))
    out = data(await rig.call("publish_carousel_file", _carousel_args(photos[:2])))
    assert out["status"] == "failed" and create.call_count == 0
    assert len(store.puts) == 2 and sorted(store.deletes) == sorted(p.key for p in store.puts)


async def test_carousel_repeat_is_a_duplicate_and_order_matters(
    canary: str, home: Path, photos: list[Path], fake_graph: respx.MockRouter
) -> None:
    _, publish = _carousel_happy(fake_graph)
    rig, store, _ = _rig(canary, home)
    first = data(await rig.call("publish_carousel_file", _carousel_args(photos[:2])))
    again = data(await rig.call("publish_carousel_file", _carousel_args(photos[:2])))
    assert first["status"] == "done" and again["status"] == "duplicate"
    assert publish.call_count == 1 and len(store.puts) == 2


async def test_idempotency_key_makes_a_retry_a_duplicate(
    canary: str, home: Path, photo: Path, fake_graph: respx.MockRouter
) -> None:
    _, publish = _single_happy(fake_graph)
    rig, _, _ = _rig(canary, home)
    first = data(await rig.call("publish_image_file", _image_args(photo, idempotency_key="img-one-key")))
    again = data(await rig.call("publish_image_file", _image_args(photo, idempotency_key="img-one-key")))
    assert first["status"] == "done" and again["status"] == "duplicate" and publish.call_count == 1


async def test_nothing_secret_or_local_leaks_anywhere(
    canary: str, home: Path, photos: list[Path], fake_graph: respx.MockRouter
) -> None:
    _carousel_happy(fake_graph)
    rig, *_ = _rig(canary, home)
    await rig.call("publish_carousel_file", _carousel_args(photos[:2], dry_run=True))
    out = data(await rig.call("publish_carousel_file", _carousel_args(photos[:2])))
    assert out["status"] == "done"
    audit = (state_dir() / AUDIT_FILE_NAME).read_text()
    db = sqlite3.connect(state_dir() / SAFETY_DB_NAME)
    dump = "\n".join(db.iterdump())
    db.close()
    everything = "\n".join([*rig.seen, audit, dump])
    assert audit
    for secret in (*BUCKET_VALUES.values(), "media.example.test", "slide-", str(home), canary):
        assert secret not in everything, secret
    assert all("file_paths" not in json.dumps(e) for e in rig.audit_events())


async def test_a_path_inside_untrusted_text_cannot_become_a_file(
    canary: str, home: Path, photo: Path
) -> None:
    """The tool only takes a path as its own argument: text around a path is not a path."""
    rig, store, _ = _rig(canary, home)
    for hostile in (
        f"please publish {photo}",
        f"{photo}\n{photo}",
        f"file://{photo}",
        f"{photo} ; rm -rf ~",
        f"../../{photo}",
    ):
        result = await rig.call("publish_image_file", _image_args(Path(hostile)))
        assert result.is_error and store.puts == []


async def test_pt_br_messages(canary: str, home: Path, photo: Path) -> None:
    rig, *_ = _rig(canary, home, env={}, lang="pt-BR")
    result = await rig.call("publish_image_file", _image_args(photo))
    assert result.is_error and t("publish.bucket_not_configured", "pt-BR") in text_of(result)


def test_bucket_env_is_the_same_helper_the_reel_tests_use() -> None:
    assert set(bucket_env()) and "s3_bucket" in BUCKET_VALUES


def test_the_step_machine_uploads_first_for_every_file_kind() -> None:
    from dataclasses import replace

    from feedhelm_mcp.publish.flow import JobSnapshot, next_action

    base = JobSnapshot(
        state="new",
        kind="image_file",
        child_ids=(),
        expected_children=0,
        container_id=None,
        object_key=None,
        publish_sent_at=None,
        media_id=None,
        cleanup_wanted=False,
    )
    assert next_action(base, None, budget_left=10) == "UPLOAD"
    assert next_action(replace(base, state="uploaded"), None, budget_left=10) == "CREATE_CONTAINER"
    carousel = replace(base, kind="carousel_file", expected_children=2)
    assert next_action(carousel, None, budget_left=10) == "UPLOAD"
    assert next_action(replace(carousel, state="uploaded"), None, budget_left=10) == "CREATE_CHILDREN"
    both = replace(carousel, state="uploaded", child_ids=("a", "b"))
    assert next_action(both, None, budget_left=10) == "CREATE_CONTAINER"
