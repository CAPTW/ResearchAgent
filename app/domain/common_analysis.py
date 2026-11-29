"""Lossless reading projection; field presence is not evidence or execution proof."""
from copy import deepcopy
from typing import Any

SCHEMA = 'COMMON_ANALYSIS_VIEW_V1'
FIELD_SCHEMA = 'COMMON_ANALYSIS_FIELD_V1'
FIELDS = (
    ('research_question', '연구 질문'), ('conditions', '성립 조건'), ('paper_type', '논문 유형'),
    ('contribution_summary', '기여 요약'), ('method_summary', '방법 요약'),
    ('evidence_summary', '근거 요약'), ('limitations', '한계'),
    ('relevance_to_topic', '주제 관련성'), ('follow_up_questions', '후속 질문'),
    ('novelty_signal', '새로움에 대한 기록'), ('practical_implications', '활용 제안'),
    ('unsupported_claims', '근거가 부족한 주장'),
)
ORIGINS = {'MODEL_INTERPRETATION', 'SOURCE_STATEMENT_RECORDED', 'HUMAN_JUDGMENT'}
EXPLICIT_STATES = {'RECORDED', 'NOT_FOUND', 'NOT_APPLICABLE', 'EXTRACTION_INCOMPLETE'}


def _text(value: Any) -> bool:
    return isinstance(value, str) or isinstance(value, list) and all(isinstance(x, str) for x in value)


def field(value: Any) -> dict[str, Any]:
    """An explicit negative needs its recorded scope; legacy blank is only missing."""
    result: dict[str, Any] = dict(state='UNRECORDED', origin='MODEL_INTERPRETATION', value=None, scope=None)
    if isinstance(value, dict):
        state, origin, scope, text = (value.get(k) for k in ('state', 'origin', 'scope', 'value'))
        valid = (value.get('schema_version') == FIELD_SCHEMA and isinstance(state, str) and state in EXPLICIT_STATES
                 and isinstance(origin, str) and origin in ORIGINS and isinstance(scope, str) and bool(scope.strip())
                 and (text is None or _text(text)))
        if valid:
            present = bool(text.strip()) if isinstance(text, str) else bool(text and any(x.strip() for x in text))
            valid = (state != 'RECORDED' or present) and (state not in {'NOT_FOUND', 'NOT_APPLICABLE'} or not present)
        if not valid:
            return dict(result, state='FORMAT_UNKNOWN')
        return dict(state=state, origin=origin, value=deepcopy(text), scope=scope)
    if value is None:
        return result
    if not _text(value):
        return dict(result, state='FORMAT_UNKNOWN')
    if value == 'NOT_ASSESSED':
        return dict(result, state='NOT_ASSESSED')
    present = bool(value.strip()) if isinstance(value, str) else any(x.strip() for x in value)
    return dict(result, state='RECORDED' if present else 'UNRECORDED', value=deepcopy(value))


def project(draft: dict[str, Any]) -> dict[str, Any]:
    return dict(schema_version=SCHEMA, fields=[dict(key=key, label=label, **field(draft.get(key))) for key, label in FIELDS])


def archive_view(archive: dict[str, Any]) -> dict[str, Any]:
    receipt = archive['receipt']
    return dict(project(receipt['draft']), analysis_id=archive['analysis_id'],
                topic_id=archive['topic_id'], input_origin=receipt['input_origin'],
                packet=deepcopy(receipt['packet']), human_review=deepcopy(archive['latest_decision']))
