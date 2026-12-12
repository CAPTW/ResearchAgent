"""The UI's simultaneous schedule write must not wait for receipt verification."""
from contextlib import closing

import pytest

from app.db.bootstrap import connect_metadata_index
from app.domain import journal_review_input
from app.repositories import journal_candidates, journal_page, journal_reviews, local_synthesis
from tests import test_journal_citation_image as images

seeded, linked, vision_case, saved = images.seeded, images.linked, images.vision_case, images.saved


@pytest.mark.parametrize("vision_case", ["mixed"], indirect=True)
def test_schedule_timestamp_can_commit_during_each_vision_read(saved, monkeypatch):
    job, candidate, _, _ = saved
    topic, key, cid = job["topic_id"], job["job_id"], candidate["candidate_id"]
    ref = candidate["citations"][0]["citation_id"]
    read = journal_review_input.validate_frozen
    writes = []

    def with_schedule_write(value):
        # A separate connection has to COMMIT while this exact check is still
        # running. No sleep or timeout adjustment can make a blocked reader pass.
        with connect_metadata_index() as db:
            db.execute("INSERT OR REPLACE INTO index_state (key, value) VALUES (?, ?)",
                       ("last_topic_schedules_updated_at", str(len(writes))))
        writes.append(value["receipt"]["receipt_id"])
        return read(value)

    monkeypatch.setattr(journal_review_input, "validate_frozen", with_schedule_write)
    reads = (
        lambda: local_synthesis.listing(topic),
        lambda: local_synthesis.get(topic, key),
        lambda: journal_candidates.listing(topic, key),
        lambda: journal_candidates.detail(topic, key, cid),
        lambda: journal_candidates.citation_image(topic, key, cid, ref),
        lambda: journal_reviews.overview(topic),
        lambda: journal_reviews.history(topic, key, cid),
    )
    for query in reads:
        before = len(writes)
        assert query()
        assert len(writes) == before + 1
    with closing(connect_metadata_index(read_only=True)) as db:
        assert db.execute("SELECT value FROM index_state WHERE key='last_topic_schedules_updated_at'").fetchone()[0] == str(len(reads) - 1)


@pytest.mark.parametrize("vision_case", ["mixed"], indirect=True)
def test_detached_result_is_from_one_snapshot_and_next_request_rechecks(saved, monkeypatch):
    job, first, second, _ = saved
    original = journal_review_input.validate_frozen
    changed = False

    def change_after_read(value):
        nonlocal changed
        if not changed:
            with connect_metadata_index() as db:
                db.execute("DROP TRIGGER journal_candidates_no_update")
                db.execute("UPDATE journal_candidates SET payload_digest=? WHERE candidate_id=?",
                           ("damaged", first["candidate_id"]))
            changed = True
        return original(value)

    monkeypatch.setattr(journal_review_input, "validate_frozen", change_after_read)
    result = journal_reviews.overview(job["topic_id"])
    assert changed
    assert [item["candidate_id"] for item in result["items"]] == [second["candidate_id"], first["candidate_id"]]
    with pytest.raises(ValueError, match="journal_candidate_integrity_invalid"):
        journal_reviews.overview(job["topic_id"])


@pytest.mark.parametrize("vision_case", ["mixed"], indirect=True)
def test_large_snapshots_keep_the_same_results_and_release_storage(saved, monkeypatch):
    job, first, _, _ = saved
    topic, key, cid = job["topic_id"], job["job_id"], first["candidate_id"]

    def read_all():
        return (local_synthesis.listing(topic), journal_reviews.overview(topic),
                journal_candidates.listing(topic, key), journal_reviews.history(topic, key, cid))

    expected = read_all()
    handles = []
    original = journal_page.TemporaryFile

    def track(**kwargs):
        handle = original(**kwargs)
        handles.append(handle)
        return handle

    monkeypatch.setattr(journal_page, "_MEMORY_LIMIT", 0)
    monkeypatch.setattr(journal_page, "TemporaryFile", track)
    assert read_all() == expected
    assert len(handles) == 4 and all(handle.closed for handle in handles)


def test_damaged_temporary_snapshot_is_rejected_and_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_page, "_MEMORY_LIMIT", 0)
    with pytest.raises(ValueError, match="synthesis_integrity_invalid"):
        with journal_page.Page() as buffer:
            with connect_metadata_index() as db:
                db.row_factory = buffer._row
                piece = db.execute("SELECT 'original' AS payload_json").fetchone()[0]
            assert journal_page.text(piece) == "original"
            piece.file.seek(0)
            piece.file.write(b"tampered")
            journal_page.text(piece)
    assert piece.file.closed
