"""Explicit local preservation and read-only owner-private period views."""
import sqlite3
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from app.auth.resource_access import ResourceAction, resource_actor_context, resource_actor_for_user
from app.auth.security import require_product_user
from app.domain import period_review as domain
from app.repositories import period_reviews as store
from app.repositories.shared_state import SharedStateError
from app.services import topic_profiles

router = APIRouter(prefix='/api/topics/{topic_id}/period-reviews', tags=['period-reviews'])


def invoke(topic: str, user: Any, operation: Callable, format: str | None = None):
    actor = resource_actor_for_user(user)
    try:
        with resource_actor_context(actor):
            profile = topic_profiles.get_topic_profile(topic, actor=actor)
            topic_profiles.authorize_topic_profile(profile, actor=actor, action=ResourceAction.UPDATE)
            if not actor.subject:
                raise KeyError()
            value = operation(actor)
            if format:
                return Response(value, media_type='text/markdown' if format == 'markdown' else 'application/json',
                                headers={'Cache-Control': 'no-store', 'Content-Disposition': f'attachment; filename="period-review.{"md" if format == "markdown" else "json"}"'})
            return JSONResponse(value, headers={'Cache-Control': 'no-store'})
    except (KeyError, FileNotFoundError, PermissionError):
        raise HTTPException(404, 'period_review_not_found') from None
    except ValueError as exc:
        code = str(exc)
        if code in {'period_review_source_changed', 'period_review_request_conflict', 'period_review_analysis_not_reviewed'}:
            raise HTTPException(409, code) from None
        if code in {'period_review_query_invalid', 'period_review_snapshot_order', 'period_review_source_limit'}:
            raise HTTPException(422, code) from None
        raise HTTPException(503, 'period_review_unavailable') from None
    except (OSError, sqlite3.Error, SharedStateError):
        raise HTTPException(503, 'period_review_unavailable') from None


@router.get('')
def listing(topic_id: str, page: int = Query(1, ge=1), limit: int = Query(10, ge=1, le=100), user=Depends(require_product_user)):
    return invoke(topic_id, user, lambda actor: store.listing(topic_id, actor.subject, page, limit))


@router.get('/preview')
def preview(topic_id: str, start_month: str, end_month: str, query: str = '',
            providers: list[str] = Query(default=[]), analysis_ids: list[str] = Query(default=[]),
            from_snapshot_id: str | None = None, to_snapshot_id: str | None = None,
            reference_id: str | None = None, user=Depends(require_product_user)):
    try:
        body = domain.Query(start_month=start_month, end_month=end_month, query=query, providers=providers,
                            analysis_ids=analysis_ids, from_snapshot_id=from_snapshot_id,
                            to_snapshot_id=to_snapshot_id, reference_id=reference_id)
    except ValueError:
        raise HTTPException(422, 'period_review_query_invalid') from None
    return invoke(topic_id, user, lambda actor: store.preview(topic_id, actor, body))


@router.post('')
async def create(topic_id: str, request: Request, user=Depends(require_product_user)):
    from app.api.saved_analyses import _body
    value = await _body(request, 20_000)
    try:
        body = domain.Create.model_validate(value)
    except ValueError:
        raise HTTPException(422, 'period_review_command_invalid') from None
    return await run_in_threadpool(invoke, topic_id, user, lambda actor: store.create(topic_id, actor, body))


@router.get('/{review_id}/export')
def export(topic_id: str, review_id: str, format: Literal['json', 'markdown'], user=Depends(require_product_user)):
    return invoke(topic_id, user, lambda actor: store.export(topic_id, actor.subject, review_id, format), format)


@router.get('/{review_id}')
def detail(topic_id: str, review_id: str, user=Depends(require_product_user)):
    return invoke(topic_id, user, lambda actor: store.detail(topic_id, actor.subject, review_id))
