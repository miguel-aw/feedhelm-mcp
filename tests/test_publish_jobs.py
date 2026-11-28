"""Persisted publish jobs: each step durable before the next remote call, dedupe, resume."""

import stat
import uuid
from pathlib import Path

import pytest

from feedhelm_mcp.publish.flow import JobSnapshot
from feedhelm_mcp.publish.jobs import PublishJobs
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from tests.fakes.clock import FakeWallClock

WINDOW = 3600


def jid() -> str:
    return uuid.uuid4().hex


def store(path: Path, clock: FakeWallClock | None = None) -> PublishJobs:
    return PublishJobs(open_db(path / SAFETY_DB_NAME), clock or FakeWallClock())


def test_create_returns_a_new_snapshot(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    job = jobs.create(job_id, "publish_image", "image", "h1", 0)
    assert isinstance(job, JobSnapshot)
    assert (job.state, job.kind, job.job_id, job.expected_children) == ("new", "image", job_id, 0)
    assert job.child_ids == () and job.container_id is None and job.publish_sent_at is None


@pytest.mark.parametrize("bad", ["", "abc", "A" * 32, "../" + "a" * 29, "g" * 32])
def test_job_id_must_be_32_hex(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="job_id"):
        store(tmp_path).create(bad, "t", "image", "h", 0)


def test_duplicate_job_id_is_refused(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    with pytest.raises(ValueError, match="exists"):
        jobs.create(job_id, "t", "image", "h2", 0)


def test_full_happy_path_persists_each_step(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "publish_carousel", "carousel", "h", 2)
    jobs.add_child(job_id, "c-b")
    jobs.add_child(job_id, "c-a")
    job = jobs.get(job_id)
    assert job is not None and job.child_ids == ("c-b", "c-a")
    jobs.set_container(job_id, "parent")
    assert jobs.get(job_id).state == "container_created"  # type: ignore[union-attr]
    jobs.mark_processing(job_id)
    jobs.mark_publish_sent(job_id)
    sent = jobs.get(job_id)
    assert sent is not None and sent.state == "publishing" and sent.publish_sent_at is not None
    jobs.mark_published(job_id, "m1", "CAPTION_NOT_ATTACHED")
    jobs.mark_verified(job_id, True, False)
    done = jobs.get(job_id)
    assert done is not None
    assert (done.state, done.media_id, done.config_issue, done.ai_read_back, done.caption_attached) == (
        "verified", "m1", "CAPTION_NOT_ATTACHED", True, False,
    )  # fmt: skip
    jobs.mark_done(job_id)
    assert jobs.get(job_id).state == "done"  # type: ignore[union-attr]


def test_reel_file_upload_step(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "publish_reel", "reel_file", "h", 0)
    jobs.mark_uploaded(job_id, "feedhelm/abc.mp4", "[REDACTED]/feedhelm/abc.mp4")
    job = jobs.get(job_id)
    assert job is not None and job.state == "uploaded" and job.object_key == "feedhelm/abc.mp4"
    assert job.public_url_masked == "[REDACTED]/feedhelm/abc.mp4"


def test_publish_sent_is_single_shot(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    jobs.set_container(job_id, "c")
    jobs.mark_publish_sent(job_id)
    with pytest.raises(ValueError, match="already"):
        jobs.mark_publish_sent(job_id)


def test_publish_sent_needs_a_container(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    with pytest.raises(ValueError, match="state"):
        jobs.mark_publish_sent(job_id)


def test_invalid_transitions_are_refused(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    with pytest.raises(ValueError, match="state"):
        jobs.mark_published(job_id, "m", None)
    with pytest.raises(ValueError, match="state"):
        jobs.mark_verified(job_id, True, True)
    with pytest.raises(ValueError, match="state"):
        jobs.mark_done(job_id)
    jobs.mark_failed(job_id, "media_invalid")
    with pytest.raises(ValueError, match="state"):
        jobs.set_container(job_id, "c")
    with pytest.raises(ValueError, match="state"):
        jobs.mark_unknown(job_id, "transient")


def test_unknown_can_be_published_after_reconcile(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    jobs.set_container(job_id, "c")
    jobs.mark_publish_sent(job_id)
    jobs.mark_unknown(job_id, "transient")
    assert jobs.get(job_id).state == "unknown"  # type: ignore[union-attr]
    jobs.mark_published(job_id, "m9", None)
    assert jobs.get(job_id).media_id == "m9"  # type: ignore[union-attr]


def test_unknown_job_id_returns_none_and_updates_raise(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    assert jobs.get(jid()) is None
    with pytest.raises(ValueError, match="unknown job"):
        jobs.set_container(jid(), "c")


def test_dedupe_returns_open_job_within_the_window(tmp_path: Path) -> None:
    clock = FakeWallClock()
    jobs = store(tmp_path, clock)
    first, second = jid(), jid()
    jobs.create(first, "t", "image", "same", 0)
    clock.advance(10)
    jobs.create(second, "t", "image", "same", 0)
    found = jobs.find_open_by_hash("same", WINDOW)
    assert found is not None and found.job_id == second
    clock.advance(WINDOW + 1)
    assert jobs.find_open_by_hash("same", WINDOW) is None
    assert jobs.find_open_by_hash("other", WINDOW) is None


def test_failed_jobs_never_block_a_new_attempt(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    jobs.mark_failed(job_id, "media_invalid")
    assert jobs.find_open_by_hash("h", WINDOW) is None


def test_done_and_unknown_jobs_still_dedupe(tmp_path: Path) -> None:
    jobs = store(tmp_path)
    job_id = jid()
    jobs.create(job_id, "t", "image", "h", 0)
    jobs.set_container(job_id, "c")
    jobs.mark_publish_sent(job_id)
    jobs.mark_unknown(job_id, "transient")
    found = jobs.find_open_by_hash("h", WINDOW)
    assert found is not None and found.job_id == job_id


def test_list_recent_newest_first_and_capped(tmp_path: Path) -> None:
    clock = FakeWallClock()
    jobs = store(tmp_path, clock)
    ids = []
    for i in range(25):
        ids.append(jid())
        jobs.create(ids[-1], "t", "image", f"h{i}", 0)
        clock.advance(1)
    recent = jobs.list_recent(100)
    assert len(recent) == 20 and recent[0].job_id == ids[-1] and recent[1].job_id == ids[-2]
    assert [j.job_id for j in jobs.list_recent(3)] == ids[-1:-4:-1]


def test_crash_resume_reads_the_persisted_container(tmp_path: Path) -> None:
    db = open_db(tmp_path / SAFETY_DB_NAME)
    jobs = PublishJobs(db, FakeWallClock())
    job_id = jid()
    jobs.create(job_id, "t", "reel_url", "h", 0)
    jobs.set_container(job_id, "container-77")
    db.close()
    reopened = store(tmp_path).get(job_id)
    assert reopened is not None
    assert (reopened.container_id, reopened.state) == ("container-77", "container_created")


def test_db_stays_private_and_is_the_safety_db(tmp_path: Path) -> None:
    store(tmp_path).create(jid(), "t", "image", "h", 0)
    path = tmp_path / SAFETY_DB_NAME
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_dump_holds_no_local_path_or_canary(tmp_path: Path, meta_like_canary: str) -> None:
    db = open_db(tmp_path / SAFETY_DB_NAME)
    jobs = PublishJobs(db, FakeWallClock())
    job_id = jid()
    jobs.create(job_id, "publish_reel", "reel_file", "hash", 0)
    jobs.mark_uploaded(job_id, "feedhelm/abc.mp4", "[REDACTED]/feedhelm/abc.mp4")
    dump = "\n".join(db.iterdump())
    assert str(tmp_path) not in dump and meta_like_canary not in dump


def test_lazy_store_creates_nothing_until_first_use(tmp_path: Path) -> None:
    from feedhelm_mcp.publish.jobs import LazyPublishJobs

    state = tmp_path / "fresh-state"
    lazy = LazyPublishJobs(lambda: state, FakeWallClock())
    assert not state.exists()
    lazy.store().create(jid(), "t", "image", "h", 0)
    assert (state / SAFETY_DB_NAME).is_file()
    assert lazy.store() is lazy.store()


def test_sql_is_parameterized() -> None:
    source = (Path(__file__).resolve().parent.parent / "src/feedhelm_mcp/publish/jobs.py").read_text()
    assert 'f"' not in source and ".format(" not in source and "% (" not in source
