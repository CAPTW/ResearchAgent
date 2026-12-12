"""Only a cited, authorized page from a verified historical review may be opened."""
import base64
from contextlib import closing
from copy import deepcopy
import hashlib
import json

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from app.api import local_synthesis as api
from app.auth.resource_access import ResourceActor
from app.auth.security import require_product_user
from app.db.bootstrap import connect_metadata_index
from app.domain import journal_exchange, journal_review_input, review_input_journal
from app.domain.temporal_memory import digest
from app.repositories import ai_review_drafts, journal_candidates, local_synthesis
from app.services import paper_bank
from tests import test_codex_vision_completion as fixture, test_journal_reviews as reviews
from tests.test_synthesis_review_inputs import select

seeded, linked, vision_case = fixture.seeded, fixture.linked, fixture.vision_case
source, completed, candidate = reviews.source, reviews.completed, reviews.candidate


@pytest.fixture
def saved(vision_case, tmp_path, request):
    case = vision_case
    if getattr(request, "param", None) == "later":
        fitz = pytest.importorskip("fitz")
        with fitz.open() as doc:
            for n in range(1, 7):
                doc.new_page().insert_text((72, 72), f"Healthy evidence on page {n}.")
            pdf = doc.tobytes()
        case["pdf"].write_bytes(pdf)
        case["body"] = case["body"].model_copy(update=dict(first_page=5, last_page=6,
                                                            expected_pdf_sha256=hashlib.sha256(pdf).hexdigest()))
    packet, contract, manifest, raw, _ = fixture.bound(case, tmp_path)
    record = fixture.completion.transport_record(contract, manifest, fixture.capture(final=raw),
                                                  origin="PRESERVED_CAPTURE_REASSESSMENT")
    with closing(connect_metadata_index()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        receipt = ai_review_drafts.append_input_receipt_in(db, record, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
    catalog = paper_bank._load_catalog(case["topic"], actor=case["actor"])[0]
    selection = select([p for p in catalog if p["paperVersionId"] == case["version"]])
    selection[0]["review_input"] = dict(receipt_id=receipt["receipt_id"],
                                         component_ids=["/evidence_spans/0/text", "/evidence_spans/1/text"])
    job = local_synthesis.create(case["topic"], selection, "journal-image", case["actor"])[0]
    for i in range(job["total_steps"]):
        job, _ = local_synthesis.advance(case["topic"], job["job_id"], i)
    frozen = journal_exchange.packet(job)
    refs = [r for r in frozen["references"] if r["kind"] == "review_input_image"]
    body = review_input_journal.Create(expected_packet_id=frozen["packet_id"], receipt_id=receipt["receipt_id"],
                                      component_ids=["/contribution_summary"])
    derived, _ = journal_candidates.save_review_input(case["topic"], job["job_id"], body, "author")
    proposal = deepcopy(derived["proposal"])
    proposal["sections"][0]["entries"][0]["citation_ids"] = [refs[1]["citation_id"]]
    imported, _ = journal_candidates.save(case["topic"], job["job_id"], json.dumps(proposal), "author")
    return job, derived, imported, refs


def endpoint(candidate, ref):
    return (f"/api/topics/{candidate['topic_id']}/local-synthesis/{candidate['job_id']}"
            f"/journal-candidates/{candidate['candidate_id']}/citations/{ref['citation_id']}/image")


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[require_product_user] = lambda: None
    with TestClient(app) as http:
        yield http


@pytest.mark.parametrize("vision_case", ["mixed", "corrupt"], indirect=True)
def test_bound_page_only_preserves_diagnostics_and_denies_wrong_bindings(saved, client, monkeypatch):
    job, derived, imported, refs = saved
    paper = job["inputs"]["papers"][0]
    pages = paper["review_input"]["receipt"]["packet"]["vision_preparation"]["vision"]["pages"]
    assert len(pages) == 2
    for candidate in (derived, imported):
        for ref in candidate["citations"]:
            response = client.get(endpoint(candidate, ref))
            assert response.status_code == 200, response.status_code
            assert response.headers["content-type"] == "image/png"
            assert response.headers["cache-control"] == "private, no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
            image = ref["image"]
            original = next(p for p in pages if p["page_number"] == image["page_number"])
            assert response.content == base64.b64decode(original["image_base64"])
            assert hashlib.sha256(response.content).hexdigest() == image["image_sha256"]
    assert journal_candidates.detail(job["topic_id"], job["job_id"], imported["candidate_id"]) == imported
    assert len(imported["packet"]["review_inputs"][0]["validation"]["execution"]["diagnostics"]) == 2
    url = endpoint(imported, refs[1])
    for denied in [endpoint(imported, refs[0]), url.replace(imported["candidate_id"], "foreign"),
                   url.replace(job["job_id"], "foreign"), url.replace(job["topic_id"], "foreign")]:
        response = client.get(denied)
        assert response.status_code == 404 and "image" not in response.headers["content-type"]
    monkeypatch.setattr(api.topic_profiles, "get_topic_profile", lambda *a, **kw: {"profile_id": "default-xrml"})
    monkeypatch.setattr(api, "resource_actor_for_user", lambda _: ResourceActor.oidc_user("public-reader"))
    assert client.get(url).status_code == 404

    def unauthenticated():
        raise HTTPException(401)

    client.app.dependency_overrides[require_product_user] = unauthenticated
    assert client.get(url).status_code == 401


def test_corruption_in_inner_binding_is_not_masked_by_prior_success_or_recomputed_outer_digest(saved, client):
    job, _, imported, refs = saved
    url = endpoint(imported, refs[1])
    assert client.get(url).status_code == 200
    for attr, val in [("image_sha256", "0" * 64), ("page_number", 1), ("width", 1), ("mime_type", "image/jpeg")]:
        bad = deepcopy(imported)
        bad["citations"][0]["image"][attr] = val
        with closing(connect_metadata_index()) as db, db:
            db.execute("DROP TRIGGER IF EXISTS journal_candidates_no_update")
            db.execute("UPDATE journal_candidates SET payload_json=?, payload_digest=? WHERE candidate_id=?",
                       (json.dumps(bad), digest(bad), imported["candidate_id"]))
        response = client.get(url)
        assert response.status_code == 503 and "image" not in response.headers["content-type"]
    paper = job["inputs"]["papers"][0]
    for key in ("original_pdf_sha256", "review_receipt_id", "paper_version_id"):
        bad_ref = deepcopy(refs[0])
        bad_ref[key] = "0" * 64
        with pytest.raises(ValueError, match="integrity_invalid"):
            journal_review_input.citation_image(paper, bad_ref)
    page = paper["review_input"]["receipt"]["packet"]["vision_preparation"]["vision"]["pages"][0]
    page["image_base64"] = base64.b64encode(b"wrong bytes").decode()
    with pytest.raises(ValueError, match="integrity_invalid"):
        journal_review_input.citation_image(paper, refs[0])


@pytest.mark.parametrize("saved", ["later"], indirect=True)
def test_original_pdf_number_is_independent_of_selection_index(saved, client):
    job, _, imported, refs = saved
    assert [ref["image"]["page_number"] for ref in refs] == [5, 6]
    response = client.get(endpoint(imported, refs[1]))
    assert response.status_code == 200
    assert hashlib.sha256(response.content).hexdigest() == refs[1]["image"]["image_sha256"]


def test_text_only_reference_cannot_be_opened_as_image(candidate, client, monkeypatch):
    monkeypatch.setattr(api.topic_profiles, "get_topic_profile", lambda *a, **kw: {"title": "Fixture topic"})
    ref = candidate["citations"][0]
    assert ref["kind"] != "review_input_image"
    response = client.get(endpoint(candidate, ref))
    assert response.status_code == 404 and "image" not in response.headers["content-type"]
