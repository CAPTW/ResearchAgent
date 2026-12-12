"""Topic discovery must keep current review separate from preserved acceptance."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from app.db.bootstrap import connect_metadata_index
from app.repositories import journal_candidates, journal_reviews as repo
from tests import test_journal_reviews as reviews

source = reviews.source
completed = reviews.completed
candidate = reviews.candidate


def test_empty_overview_does_not_initialize_tables(completed):
    assert repo.overview("topic") == dict(items=[], total=0, page=1, limit=10)
    with closing(connect_metadata_index(read_only=True)) as c:
        assert not journal_candidates._exists(c) and not repo._exists(c)


def test_pagination_and_current_state_are_independent_of_last_acceptance(candidate, source):
    initial = repo.overview("topic")["items"][0]
    assert initial["latest_review"] is None and initial["last_acceptance"] is None
    first, _ = reviews.save(candidate, reviews.body(candidate))
    held, _ = reviews.save(candidate, reviews.body(candidate, "hold", first["review_id"], "held"))
    another, _ = journal_candidates.save("topic", candidate["job_id"], json.dumps(dict(candidate["proposal"], title="Unreviewed second candidate")), "importer")
    assert repo.overview("topic", 1, 1)["items"][0]["candidate_id"] == another["candidate_id"]
    row = repo.overview("topic", 2, 1)["items"][0]
    assert row["latest_review"]["state"] == "held"
    assert row["latest_review"]["review_id"] == held["review_id"]
    assert row["last_acceptance"]["review_id"] == first["review_id"]
    assert row["last_acceptance"]["version_id"] == first["report"]["version_id"]
    assert "content" not in row["last_acceptance"]
    assert "entries" not in row["latest_review"]
    assert repo.overview("topic", 3, 1)["items"] == []
    assert repo.overview("other-topic")["total"] == 0
    second, _ = reviews.save(candidate, reviews.body(candidate, "again", held["review_id"]))
    source[0]["_raw"]["abstract"] = "MUTATED CURRENT SOURCE"
    row = repo.overview("topic", 2, 1)["items"][0]
    assert row["latest_review"]["review_id"] == second["review_id"]
    assert row["last_acceptance"]["version_id"] == second["report"]["version_id"]
    assert row["title"] == candidate["proposal"]["title"]
    assert repo.detail("topic", candidate["job_id"], candidate["candidate_id"], first["review_id"]) == first


@pytest.mark.parametrize("part", ["candidate", "latest", "acceptance"])
def test_corruption_is_an_error_not_missing_or_successful_history(candidate, part):
    first, _ = reviews.save(candidate, reviews.body(candidate))
    held, _ = reviews.save(candidate, reviews.body(candidate, "hold", first["review_id"], "held"))
    with closing(connect_metadata_index()) as c, c:
        if part == "candidate":
            c.execute("DROP TRIGGER journal_candidates_no_update")
            c.execute("UPDATE journal_candidates SET payload_digest='damaged'")
        else:
            c.execute("DROP TRIGGER journal_review_no_update")
            c.execute("UPDATE journal_candidate_reviews SET payload_digest='damaged' WHERE review_id=?", (held["review_id"] if part == "latest" else first["review_id"],))
    with pytest.raises(ValueError, match="integrity_invalid"):
        repo.overview("topic")


def test_overview_reads_one_snapshot_during_a_competing_review(candidate, monkeypatch):
    first, _ = reviews.save(candidate, reviews.body(candidate))
    original = journal_candidates._get
    changed = False
    prepared = Event()
    future = None
    monkeypatch.setattr(repo, "checkpoint", lambda phase: prepared.set() if phase == "after_review" else None)

    def concurrent_review(*args):
        nonlocal changed, future
        value = original(*args)
        if not changed:
            changed = True
            future = pool.submit(reviews.save, candidate, reviews.body(candidate, "hold", first["review_id"], "held"))
            assert prepared.wait(5), "Competing writer must reach its commit while the read is open"
        return value

    monkeypatch.setattr(journal_candidates, "_get", concurrent_review)
    with ThreadPoolExecutor(max_workers=1) as pool:
        row = repo.overview("topic")["items"][0]
        assert future is not None
        future.result(timeout=5)
    assert row["latest_review"]["review_id"] == row["last_acceptance"]["review_id"] == first["review_id"]
    assert repo.overview("topic")["items"][0]["latest_review"]["state"] == "held"


@pytest.mark.parametrize("page,limit", [(0, 10), (1, 0), (1, 101)])
def test_invalid_pagination(page, limit):
    with pytest.raises(ValueError, match="pagination_invalid"):
        repo.overview("topic", page, limit)


@pytest.mark.parametrize("count", [1, 3, 10])
def test_overview_verifies_each_job_once_per_request_and_each_candidate(source, monkeypatch, count):
    from app.domain import journal_review_input as inputs
    from tests.test_review_input_journal import command, make_job

    job, receipt = make_job(source)
    first = journal_candidates.save_review_input("topic", job["job_id"], command(job, receipt), "owner")[0]
    ids = [first["candidate_id"]]
    for i in range(1, count):
        raw = json.dumps(dict(first["proposal"], title=f"Import {i}"))
        ids.append(journal_candidates.save("topic", job["job_id"], raw, "owner")[0]["candidate_id"])
    checks, reads = [], []
    verify, read = inputs.validate_frozen, journal_candidates._read

    def observe(value):
        checks.append(value["receipt"]["receipt_id"])
        return verify(value)

    def observe_read(row, job):
        reads.append(row["candidate_id"])
        return read(row, job)

    monkeypatch.setattr(inputs, "validate_frozen", observe)
    monkeypatch.setattr(journal_candidates, "_read", observe_read)
    for n in (1, 2):
        page = repo.overview("topic", limit=100)
        assert [item["candidate_id"] for item in page["items"]] == ids[::-1]
        assert checks == [receipt["receipt_id"]] * n
        assert reads == ids[::-1] * n


def test_interleaved_jobs_preserve_order_and_reject_late_candidate_damage(source):
    from app.domain.temporal_memory import digest
    from tests.test_review_input_journal import command, make_job

    saved = []
    for name in ("first", "second"):
        job, receipt = make_job(source, request=name, text=name)
        saved.append(journal_candidates.save_review_input("topic", job["job_id"], command(job, receipt), "owner")[0])
    assert saved[0]["job_id"] != saved[1]["job_id"]
    first = saved[0]
    saved.append(journal_candidates.save("topic", first["job_id"], json.dumps(first["proposal"]), "owner")[0])
    assert [row["candidate_id"] for row in repo.overview("topic")["items"]] == [c["candidate_id"] for c in reversed(saved)]
    first["citations"][0]["text"] += " altered"
    with closing(connect_metadata_index()) as c, c:
        c.execute("DROP TRIGGER journal_candidates_no_update")
        c.execute("UPDATE journal_candidates SET payload_json=?, payload_digest=? WHERE candidate_id=?",
                  (json.dumps(first), digest(first), first["candidate_id"]))
    with pytest.raises(ValueError, match="integrity_invalid"):
        repo.overview("topic")
