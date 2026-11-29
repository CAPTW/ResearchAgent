"""Owner-private immutable period records on the existing transaction boundary."""
from contextlib import closing
import json
import sqlite3
from typing import Any

from app.auth.resource_access import ResourceActor
from app.db.bootstrap import connect_metadata_index
from app.domain import period_review as domain
from app.repositories.files import iso_now_utc
from app.services import period_reviews as sources


def checkpoint(phase: str) -> None:
    """Failure-injection seam; production does nothing."""


def _exists(c: sqlite3.Connection) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='period_reviews'").fetchone() is not None


def _initialize(c: sqlite3.Connection) -> None:
    c.execute('''CREATE TABLE IF NOT EXISTS period_reviews (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT, review_id TEXT NOT NULL UNIQUE,
        topic_id TEXT NOT NULL, owner_id TEXT NOT NULL, request_id TEXT NOT NULL,
        request_digest TEXT NOT NULL, payload_json TEXT NOT NULL, payload_digest TEXT NOT NULL,
        UNIQUE(topic_id,owner_id,request_id))''')
    for operation in ('UPDATE', 'DELETE'):
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS period_reviews_no_{operation.lower()}
            BEFORE {operation} ON period_reviews BEGIN SELECT RAISE(ABORT,'period_review_immutable'); END''')


def _read(row: sqlite3.Row) -> dict[str, Any]:
    try:
        value = json.loads(row['payload_json'])
        command = domain.Create.model_validate(value['command'])
        if (value['schema_version'] != domain.SCHEMA or domain.digest(value) != row['payload_digest']
                or any(value[key] != row[key] for key in ('review_id', 'topic_id', 'owner_id'))
                or command.request_id != row['request_id'] or domain.digest(command.model_dump()) != row['request_digest']
                or value['review_id'] != 'period_' + domain.digest([value['topic_id'], value['owner_id'], command.request_id])
                or value['inputs']['topic_id'] != value['topic_id'] or value['inputs']['schema_version'] != domain.SCHEMA
                or value['inputs']['query'] != command.query.model_dump()
                or value['input_digest'] != domain.digest(value['inputs']) or value['input_digest'] != command.expected_input_digest
                or value['summary'] != domain.summarize(value['inputs'])
                or value['markdown'] != domain.render(value['inputs'], value['summary'])):
            raise ValueError()
        return value
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError('period_review_integrity_invalid') from None


def _get(c: sqlite3.Connection, topic: str, actor: str, identity: str) -> dict[str, Any]:
    row = c.execute('SELECT * FROM period_reviews WHERE topic_id=? AND owner_id=? AND review_id=?',
                    (topic, actor, identity)).fetchone() if _exists(c) else None
    if row is None:
        raise KeyError('period_review_not_found')
    return _read(row)


def _inputs(c: sqlite3.Connection, topic: str, actor: ResourceActor, query: domain.Query) -> dict[str, Any]:
    if not actor.subject:
        raise KeyError('period_review_not_found')
    reference = _get(c, topic, actor.subject, query.reference_id) if query.reference_id else None
    return sources.capture(c, topic, actor, query, reference)


def preview(topic: str, actor: ResourceActor, query: domain.Query) -> dict[str, Any]:
    with closing(connect_metadata_index(read_only=True)) as c:
        c.execute('BEGIN')
        inputs = _inputs(c, topic, actor, query)
        summary = domain.summarize(inputs)
        return dict(inputs=inputs, input_digest=domain.digest(inputs), summary=summary,
                    observed_at=iso_now_utc(), can_preserve=summary['unreviewed_analyses'] == 0,
                    markdown=domain.render(inputs, summary))


def create(topic: str, actor: ResourceActor, command: domain.Create) -> dict[str, Any]:
    command = domain.Create.model_validate(command.model_dump())
    if not actor.subject:
        raise KeyError('period_review_not_found')
    request_digest = domain.digest(command.model_dump())
    with closing(connect_metadata_index()) as c, c:
        c.execute('BEGIN IMMEDIATE')
        _initialize(c)
        row = c.execute('SELECT * FROM period_reviews WHERE topic_id=? AND owner_id=? AND request_id=?',
                        (topic, actor.subject, command.request_id)).fetchone()
        if row:
            if row['request_digest'] != request_digest:
                raise ValueError('period_review_request_conflict')
            return _read(row)
        inputs = _inputs(c, topic, actor, command.query)
        if domain.digest(inputs) != command.expected_input_digest:
            raise ValueError('period_review_source_changed')
        summary = domain.summarize(inputs)
        if summary['unreviewed_analyses']:
            raise ValueError('period_review_analysis_not_reviewed')
        value: dict[str, Any] = dict(schema_version=domain.SCHEMA,
                     review_id='period_' + domain.digest([topic, actor.subject, command.request_id]),
                     topic_id=topic, owner_id=actor.subject, created_at=iso_now_utc(),
                     command=command.model_dump(), input_digest=domain.digest(inputs), inputs=inputs,
                     summary=summary, markdown=domain.render(inputs, summary), acceptance='PRESERVED_NOT_ADOPTED')
        checkpoint('before_insert')
        c.execute('INSERT INTO period_reviews(review_id,topic_id,owner_id,request_id,request_digest,payload_json,payload_digest) VALUES(?,?,?,?,?,?,?)',
                  (value['review_id'], topic, actor.subject, command.request_id, request_digest, domain.preserved_json(value), domain.digest(value)))
        checkpoint('after_insert')
        return _get(c, topic, actor.subject, value['review_id'])


def detail(topic: str, actor: str, identity: str) -> dict[str, Any]:
    with closing(connect_metadata_index(read_only=True)) as c:
        c.execute('BEGIN')
        return _get(c, topic, actor, identity)


def listing(topic: str, actor: str, page: int = 1, limit: int = 10) -> dict[str, Any]:
    if page < 1 or not 1 <= limit <= 100:
        raise ValueError('period_review_query_invalid')
    with closing(connect_metadata_index(read_only=True)) as c:
        c.execute('BEGIN')
        if not _exists(c):
            return dict(items=[], total=0, page=page, limit=limit)
        total = c.execute('SELECT count(*) FROM period_reviews WHERE topic_id=? AND owner_id=?', (topic, actor)).fetchone()[0]
        rows = c.execute('SELECT * FROM period_reviews WHERE topic_id=? AND owner_id=? ORDER BY sequence DESC LIMIT ? OFFSET ?',
                         (topic, actor, limit, (page - 1) * limit)).fetchall()
        items = []
        for row in rows:
            value = _read(row)
            items.append(dict(review_id=value['review_id'], created_at=value['created_at'],
                              start_month=value['inputs']['query']['start_month'], end_month=value['inputs']['query']['end_month'],
                              summary=value['summary'], acceptance=value['acceptance']))
        return dict(items=items, total=total, page=page, limit=limit)


def export(topic: str, actor: str, identity: str, format: str) -> str:
    value = detail(topic, actor, identity)
    if format == 'markdown':
        return value['markdown']
    if format == 'json':
        return domain.preserved_json(value)
    raise ValueError('period_review_format_invalid')
