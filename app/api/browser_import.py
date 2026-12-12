"""Local, authenticated batch operations with bounded, redacted input errors."""
from typing import Callable, TypeVar
from urllib.parse import urlsplit
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from app.auth.config import get_auth_settings
from app.auth.resource_access import ResourceActor, resource_actor_context, resource_actor_for_user
from app.auth.security import require_product_user
from app.auth.security_types import ProductUser
from app.domain import browser_import as domain
from app.repositories.shared_state import SharedStateError
from app.services import browser_import as service

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)


def _local(request: Request) -> None:
    if request.url.hostname not in {"127.0.0.1", "localhost"}:
        raise HTTPException(403, "browser_import_local_only")


router = APIRouter(tags=["browser-import"], dependencies=[Depends(_local)])
ROOT = "/api/topics/{topic_id}/browser-imports"


def _call(user: ProductUser, operation: Callable[[ResourceActor], T]) -> T:
    actor = resource_actor_for_user(user)
    try:
        with resource_actor_context(actor):
            return operation(actor)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "browser_import_not_found") from None
    except PermissionError:
        raise HTTPException(403, "browser_import_forbidden") from None
    except ValidationError:
        raise HTTPException(422, "browser_import_invalid") from None
    except ValueError as exc:
        code = str(exc)
        if not code.startswith(("browser_import_", "browser_collection_pdf_")) or len(code) > 100:
            code = "browser_import_invalid"
        raise HTTPException(409 if "conflict" in code else 422, code) from None
    except (OSError, sqlite3.Error, SharedStateError):
        raise HTTPException(503, "browser_import_store_unavailable") from None


def _origin(request: Request, content_type: str) -> None:
    if request.headers.get("content-type", "").split(";")[0].strip() != content_type:
        raise HTTPException(415, "browser_import_content_type_required")
    origin = request.headers.get("origin")
    if origin:
        from app.main import _resolve_allowed_origins
        server = urlsplit(str(request.base_url))
        if origin not in {f"{server.scheme}://{server.netloc}", *_resolve_allowed_origins(get_auth_settings())}:
            raise HTTPException(403, "browser_import_origin_rejected")


async def _bytes(request: Request, limit: int) -> bytes:
    result = bytearray()
    async for chunk in request.stream():
        if len(result) + len(chunk) > limit:
            raise HTTPException(413, "browser_import_size_exceeded")
        result.extend(chunk)
    return bytes(result)


async def _model(request: Request, model: type[M]) -> M:
    _origin(request, "application/json")
    raw = await _bytes(request, 1_000_000)
    try:
        return model.model_validate_json(raw)
    except (ValueError, TypeError):
        raise HTTPException(422, "browser_import_invalid_request") from None


@router.get(ROOT)
def listing(topic_id: str, user: ProductUser = Depends(require_product_user)) -> dict[str, object]:
    return {"batches": _call(user, lambda actor: service.listing(topic_id, actor))}


@router.post(ROOT)
async def create(topic_id: str, request: Request, user: ProductUser = Depends(require_product_user)) -> dict[str, object]:
    # Verify topic authority before reading or parsing untrusted payloads.
    _call(user, lambda actor: service._topic(topic_id, actor))
    value = await _model(request, domain.Create)
    return await run_in_threadpool(_call, user, lambda actor: service.create(topic_id, value, actor))


@router.get(ROOT + "/{batch_id}")
def detail(topic_id: str, batch_id: str, user: ProductUser = Depends(require_product_user)) -> dict[str, object]:
    return _call(user, lambda actor: service.detail(topic_id, batch_id, actor))


@router.put(ROOT + "/{batch_id}/items/{item_id}/pdf")
async def upload(topic_id: str, batch_id: str, item_id: str, request: Request,
                 user: ProductUser = Depends(require_product_user)) -> dict[str, object]:
    _call(user, lambda actor: service.detail(topic_id, batch_id, actor))
    _origin(request, "application/pdf")
    raw = await _bytes(request, domain.MAX_PDF_BYTES)
    return await run_in_threadpool(_call, user, lambda actor: service.upload(topic_id, batch_id, item_id, raw, actor))


@router.get(ROOT + "/{batch_id}/items/{item_id}/pdf")
def pdf(topic_id: str, batch_id: str, item_id: str, user: ProductUser = Depends(require_product_user)) -> FileResponse:
    path = _call(user, lambda actor: service.preview_pdf(topic_id, batch_id, item_id, actor))
    return FileResponse(path, media_type="application/pdf", filename="selected-paper.pdf",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.post(ROOT + "/{batch_id}/confirm")
async def confirm(topic_id: str, batch_id: str, request: Request,
                  user: ProductUser = Depends(require_product_user)) -> dict[str, object]:
    _call(user, lambda actor: service.detail(topic_id, batch_id, actor))
    value = await _model(request, domain.Confirm)
    return await run_in_threadpool(_call, user, lambda actor: service.confirm(topic_id, batch_id, value, actor))
