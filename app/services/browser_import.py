"""Local batch ingestion. No URL fetching, cookie access or provider calls."""
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile

from app.auth.resource_access import ResourceAction, ResourceActor, owner_user_id_for_actor
from app.domain import browser_import as domain, review_pdf_attachment
from app.repositories import browser_import as repository, files, metadata_index, runs, shared_state
from app.repositories.file_locks import file_lock
from app.repositories.jsonl import read_jsonl_strict_with_line_numbers
from app.services import browser_collection, paper_bank, paper_occurrences, review_pdf_attachment as attachments, topic_profiles


def _topic(topic: str, actor: ResourceActor) -> str:
    profile = topic_profiles.get_topic_profile(topic, actor=actor)
    topic_profiles.authorize_topic_profile(profile, actor=actor, action=ResourceAction.UPDATE)
    return str(profile["topic"])


def _access(batch: domain.Batch, topic: str, actor: ResourceActor) -> None:
    if (batch.topic_id != topic or batch.creator_auth_mode != actor.auth_mode
            or batch.owner_user_id != owner_user_id_for_actor(actor)):
        raise KeyError("browser_import_not_found")
    _topic(topic, actor)


def _public(batch: domain.Batch) -> dict[str, object]:
    value: dict[str, object] = batch.model_dump(exclude={"owner_user_id", "creator_auth_mode"})
    value["preview_digest"] = domain.preview_digest(batch)
    return value


def create(topic: str, request: domain.Create, actor: ResourceActor) -> dict[str, object]:
    _topic(topic, actor)
    initial = domain.Batch(batch_id="bi_" + domain.digest([topic, actor.auth_mode, owner_user_id_for_actor(actor), request.request_id]),
        topic_id=topic, owner_user_id=owner_user_id_for_actor(actor), creator_auth_mode=actor.auth_mode,
        request=request, created_at=files.iso_now_utc(), items=[domain.Item(observation=i) for i in request.items])

    def operation(batch: domain.Batch) -> dict[str, object]:
        _access(batch, topic, actor)
        if batch.request != request:
            raise ValueError("browser_import_request_conflict")
        return _public(batch)

    return repository.mutate(initial.batch_id, operation, initial)


def detail(topic: str, batch_id: str, actor: ResourceActor) -> dict[str, object]:
    batch = repository.read(batch_id)
    _access(batch, topic, actor)
    return _public(batch)


def listing(topic: str, actor: ResourceActor) -> list[dict[str, object]]:
    _topic(topic, actor)
    result = []
    for batch_id in repository.ids():
        batch = repository.read(batch_id)
        try:
            _access(batch, topic, actor)
        except FileNotFoundError:
            continue
        except KeyError:
            continue
        result.append(_public(batch))
    return sorted(result, key=lambda b: (str(b["created_at"]), str(b["batch_id"])), reverse=True)


def _item(batch: domain.Batch, item_id: str) -> domain.Item:
    for item in batch.items:
        if item.observation.item_id == item_id:
            return item
    raise KeyError("browser_import_item_not_found")


def checked_pdf(batch: domain.Batch, item: domain.Item) -> Path:
    if item.pdf is None:
        raise ValueError("browser_import_pdf_required")
    path = repository.path(batch.batch_id, item.pdf.sha256 + ".pdf")
    if not path.is_file() or path.stat().st_size != item.pdf.bytes:
        raise ValueError("browser_import_pdf_changed")
    if hashlib.sha256(path.read_bytes()).hexdigest() != item.pdf.sha256:
        raise ValueError("browser_import_pdf_changed")
    return path


def preview_pdf(topic: str, batch_id: str, item_id: str, actor: ResourceActor) -> Path:
    batch = repository.read(batch_id)
    _access(batch, topic, actor)
    return checked_pdf(batch, _item(batch, item_id))


def upload(topic: str, batch_id: str, item_id: str, raw: bytes, actor: ResourceActor) -> dict[str, object]:
    batch = repository.read(batch_id)
    _access(batch, topic, actor)
    expected = _item(batch, item_id).observation
    if len(raw) != expected.bytes or hashlib.sha256(raw).hexdigest() != expected.sha256:
        raise ValueError("browser_import_pdf_changed")
    # Reuse the bounded real-parser gate; arXiv/download ownership is not part
    # of this byte-only helper. Keep the extension's acquisition contract intact.
    pages = browser_collection._validate_pdf(raw)

    def operation(current: domain.Batch) -> dict[str, object]:
        _access(current, topic, actor)
        item = _item(current, item_id)
        path = repository.path(batch_id, expected.sha256 + ".pdf")
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("browser_import_pdf_changed")
        else:
            temporary: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as writer:
                    temporary = Path(writer.name)
                    writer.write(raw)
                    writer.flush()
                    os.fsync(writer.fileno())
                _access(current, topic, actor)
                repository.path(batch_id, expected.sha256 + ".pdf")
                temporary.rename(path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        item.pdf = domain.Pdf(sha256=expected.sha256, bytes=expected.bytes, pages=pages)
        item.error = None
        return _public(current)

    return repository.mutate(batch_id, operation)


def _save(batch: domain.Batch, item: domain.Item, actor: ResourceActor) -> domain.Saved:
    topic_name = _topic(batch.topic_id, actor)
    observation = item.observation
    path = checked_pdf(batch, item)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != observation.sha256:
        raise ValueError("browser_import_pdf_changed")
    browser_collection._validate_pdf(raw)
    if observation.doi:
        work: object = ["doi", observation.doi.lower()]
    elif observation.native_id:
        work = [observation.provider, observation.native_id]
    else:
        work = ["observation", batch.batch_id, observation.item_id]
    identity = domain.digest([batch.topic_id, batch.creator_auth_mode, batch.owner_user_id,
        work, observation.version, observation.sha256])
    run_id = "import-" + identity
    # Unknown bibliographic versions remain unknown in provenance. A distinct
    # internal observation coordinate prevents DOI-only merging of unlike PDFs.
    version = observation.version or "observation-" + observation.sha256
    paths = runs.build_run_paths(run_id)
    triage_path = paths.triage_dir / "triage.jsonl"
    for p in (paths.run_json_path, triage_path):
        repository.checked(p)
    lock = repository.checked(repository.root() / "paper_locks" / (identity + ".lock"))
    lock.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(lock):
        _access(batch, batch.topic_id, actor)
        provenance = dict(acquisition_mode="browser_ui_observation", source_url=observation.source_url,
            version=observation.version, pdf_sha256=observation.sha256,
            pdf_identity_binding="USER_CONFIRMED_NOT_INDEPENDENTLY_VERIFIED", external_ai_state="NOT_SENT")
        triage: dict[str, object] = dict(source_provider=observation.provider, source=observation.provider,
            title=observation.title, authors=observation.authors, entry_url=observation.source_url,
            abstract=observation.abstract, published=observation.published, version=version,
            occurrence_id="occ-" + identity[:32], collection_provenance=provenance)
        if observation.native_id:
            triage["paper_id"] = observation.native_id
        if observation.doi:
            triage["doi"] = observation.doi.lower()
        if triage_path.exists():
            if [row for _, row in read_jsonl_strict_with_line_numbers(triage_path)] != [triage]:
                raise ValueError("browser_import_metadata_conflict")
        else:
            _access(batch, batch.topic_id, actor)
            paper_occurrences.write_triage_records(triage_path, [triage])
        if paths.run_json_path.exists():
            old = runs.load_run_record(run_id)
            if old.get("browser_import_identity") != identity or old.get("owner_user_id") != batch.owner_user_id:
                raise ValueError("browser_import_run_conflict")
        else:
            runs.ensure_run_layout(run_id)
            runs.save_run_record(dict(run_id=run_id, topic=topic_name, topic_profile_id=batch.topic_id,
                owner_user_id=batch.owner_user_id, status="completed", source="browser_import", write_legacy=False,
                browser_import_identity=identity,
                browser_import_origin={"batch_id": batch.batch_id, "item_id": observation.item_id,
                                       "observed_at": observation.observed_at},
                created_at=batch.created_at, updated_at=batch.created_at,
                started_at=batch.created_at, finished_at=batch.created_at,
                request={"source_provider": observation.provider, "collection": provenance},
                counts={"triage_items": 1}, artifacts={"triage_jsonl": "run:triage/triage.jsonl"},
                warnings=["Local import completed; not extracted or reviewed."]))
        catalog, _, _, _ = paper_bank._load_catalog(batch.topic_id, actor=actor)
        paper = next(p for p in catalog if any(o["runId"] == run_id for o in p["compatibility"]["occurrences"]))
        occurrence = next(o for o in paper["compatibility"]["occurrences"] if o["runId"] == run_id)
        target = review_pdf_attachment.target_id(batch.topic_id, paper["paperVersionId"], run_id, occurrence["paperId"])
        receipt = attachments.attach(batch.topic_id, paper["paperVersionId"], target, observation.sha256, raw, actor)
        metadata_index.index_run(run_id)
        return domain.Saved(run_id=run_id, paper_version_id=paper["paperVersionId"],
            canonical_paper_id=paper["canonicalPaperId"], attachment_id=receipt["attachment"]["attachment_id"])


def confirm(topic: str, batch_id: str, request: domain.Confirm, actor: ResourceActor) -> dict[str, object]:
    batch = repository.read(batch_id)
    _access(batch, topic, actor)
    if request.preview_digest != domain.preview_digest(batch):
        raise ValueError("browser_import_preview_conflict")
    for item_id in request.item_ids:
        item = _item(batch, item_id)
        if item.observation.association_issue != "none_observed":
            raise ValueError("browser_import_association_on_hold")
        checked_pdf(batch, item)
    # Commit each selected item independently. A later failure never rolls the
    # status of an already saved item back to ready, nor triggers its re-import.
    for item_id in request.item_ids:
        def operation(current: domain.Batch) -> None:
            _access(current, topic, actor)
            if request.preview_digest != domain.preview_digest(current):
                raise ValueError("browser_import_preview_conflict")
            item = _item(current, item_id)
            if item.saved is not None:
                return
            try:
                saved = _save(current, item, actor)
                if item.saved is not None and item.saved != saved:
                    raise ValueError("browser_import_saved_identity_conflict")
                item.saved = saved
                item.error = None
            except (ValueError, OSError, sqlite3.Error, shared_state.SharedStateError):
                item.error = "browser_import_item_save_failed"
        repository.mutate(batch_id, operation)
    return detail(topic, batch_id, actor)
