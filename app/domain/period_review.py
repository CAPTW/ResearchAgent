"""Deterministic, scoped period reading. No inference, model or source IO."""
from collections import Counter
from copy import deepcopy
from datetime import datetime
import re
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.journal_exchange import preserved_json, sha

SCHEMA = 'PERIOD_REVIEW_V1'
FORMULA = 'PERIOD_PUBLICATION_EARLIEST_RECORDED_MONTH_V1'
MAX_INPUT_BYTES = 20_000_000
Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class Query(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start_month: str = Field(pattern=r'^\d{4}-\d{2}$')
    end_month: str = Field(pattern=r'^\d{4}-\d{2}$')
    query: str = Field(default='', max_length=500)
    providers: list[Identifier] = Field(default_factory=list, max_length=30)
    analysis_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    from_snapshot_id: Identifier | None = None
    to_snapshot_id: Identifier | None = None
    reference_id: Identifier | None = None

    @model_validator(mode='after')
    def bounded(self):
        for value in (self.start_month, self.end_month):
            datetime.strptime(value, '%Y-%m')
        if self.start_month >= self.end_month or bool(self.from_snapshot_id) != bool(self.to_snapshot_id):
            raise ValueError('period_review_query_invalid')
        self.providers = sorted(set(self.providers))
        self.analysis_ids = sorted(set(self.analysis_ids))
        preserved_json(self.model_dump()).encode('utf-8')
        return self


class Create(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
    expected_input_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    query: Query


def digest(value: Any) -> str:
    return sha(preserved_json(value))


def publication(value: Any) -> dict[str, Any]:
    if value is None or isinstance(value, str) and not value.strip():
        return dict(state='MISSING', month=None, precision=None, recorded=value)
    if not isinstance(value, str):
        return dict(state='INVALID', month=None, precision=None, recorded=value)
    try:
        if re.fullmatch(r'\d{4}-\d{2}', value):
            datetime.strptime(value, '%Y-%m')
            return dict(state='KNOWN', month=value, precision='MONTH', recorded=value)
        if not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|T)', value):
            raise ValueError()
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dict(state='KNOWN', month=f'{parsed.year:04d}-{parsed.month:02d}',
                    precision='DAY' if len(value) == 10 else 'TIMESTAMP', recorded=value)
    except ValueError:
        return dict(state='INVALID', month=None, precision=None, recorded=value)


def summarize(inputs: dict[str, Any]) -> dict[str, Any]:
    query = inputs['query']
    works: dict[str, list[dict[str, Any]]] = {}
    for version in inputs['papers']:
        works.setdefault(version['canonical_paper_id'], []).append(version)
    months: Counter[str] = Counter()
    unknown = outside = 0
    selected: list[str] = []
    for identity, versions in sorted(works.items()):
        known = [v['publication']['month'] for v in versions if v['publication']['state'] == 'KNOWN']
        if not known:
            unknown += 1
            continue
        month = min(known)
        if query['start_month'] <= month < query['end_month']:
            months[month] += 1
            selected.append(identity)
        else:
            outside += 1
    analyses = inputs['analyses']
    return dict(scope_papers=len(works), scope_versions=len(inputs['papers']), period_papers=len(selected),
                period_paper_ids=selected, publication_months=[dict(month=k, papers=v) for k, v in sorted(months.items())],
                unknown_date_papers=unknown, outside_period_papers=outside,
                invalid_date_versions=sum(v['publication']['state'] == 'INVALID' for v in inputs['papers']),
                filtered_out_papers=inputs['scope']['filtered_out_papers'],
                selected_analyses=len(analyses), unlinked_analyses=sum(a['link']['state'] != 'VERIFIED' for a in analyses),
                unreviewed_analyses=sum(not a['decision'] or a['decision']['state'] != 'reviewed' for a in analyses),
                analysis_coverage=dict(state='UNAVAILABLE' if selected else 'INSUFFICIENT_DENOMINATOR',
                                       numerator=None, denominator=len(selected), reason='NO_VERIFIED_LIBRARY_BINDING'),
                library_change=deepcopy(inputs['library_change']), comparability=deepcopy(inputs['comparability']))


def comparable(scope: dict[str, Any], reference: dict[str, Any] | None) -> dict[str, Any]:
    if reference is None:
        return dict(state='NO_REFERENCE', reasons=[])
    previous = reference['scope']
    reasons = [key for key in ('query', 'providers', 'date_basis', 'denominator_rule', 'classification_version', 'formula_version')
               if scope.get(key) != previous.get(key)]
    for label, item in (('current', scope), ('reference', previous)):
        if item.get('search_scope_state') != 'RECORDED':
            reasons.append(label + '_search_scope_unknown')
    if scope.get('search_scopes') != previous.get('search_scopes'):
        reasons.append('search_scopes_changed')
    return dict(state='CONDITIONS_MATCH' if not reasons else 'CONDITIONS_DIFFER', reasons=reasons)


def render(inputs: dict[str, Any], summary: dict[str, Any]) -> str:
    def quote(value: str) -> str:
        return '\n'.join('> ' + line for line in value.splitlines())
    scope = inputs['scope']
    q = inputs['query']
    lines = ['# 기간 리뷰 · 보존된 로컬 기록', '',
             f"기간: {q['start_month']} 포함 — {q['end_month']} 제외", '',
             '## 범위와 누락', '', quote(scope['query'] or '전체 로컬 범위'),
             f"- 범위 논문 {summary['scope_papers']} / 버전 {summary['scope_versions']}",
             f"- 기간 내 {summary['period_papers']} / 날짜 미확인 {summary['unknown_date_papers']} / 기간 밖 {summary['outside_period_papers']}",
             f"- 필터로 제외한 논문 {summary['filtered_out_papers']}",
             '- 출판월은 선택된 버전의 published 중 가장 이른 기록 월입니다. 원출판월의 독립 검증은 아닙니다.',
             '- 갱신일·실행일은 출판일을 대체하지 않습니다. 빈 월은 수집 범위 전체의 무발표를 뜻하지 않습니다.', '',
             '## 관측된 변화', '', quote(preserved_json(summary['library_change'])),
             '스냅샷 변화는 두 관측 사이의 전체 주제 구성원 차이이며 실제 반입 시각이나 위 출판 기간의 흐름이 아닙니다.',
             '검색 범위의 동일성은 스냅샷 ID만으로 확인되지 않습니다.', '',
             '## 출판월 분포', '']
    lines.extend(f"- {row['month']}: {row['papers']}편" for row in summary['publication_months'])
    lines += ['', '## 저장된 분석과 질문', '',
              '아래 분석은 별도 개인 기록입니다. 연결 미확인 분석을 라이브러리 분모나 검토율에 합치지 않습니다.']
    for record in inputs['analyses']:
        lines += ['', '### ' + record['analysis_id'], '',
                  f"출처: {record['input_origin']} · 연결: {record['link']['state']}",
                  '사람의 검토: ' + (record['decision']['state'] if record['decision'] else '기록 없음')]
        for field in record['common']['fields']:
            lines += ['', '#### ' + field['label'], '', quote(preserved_json(field))]
        lines += ['', '응답 전체에 제공된 보존 발췌입니다. 문장별 지지와 과학적 타당성은 미확인입니다.']
        for span in record['receipt']['packet'].get('evidence_spans', []):
            lines += ['', quote(str(span.get('span_id', ''))), quote(str(span.get('text', ''))),
                      quote(preserved_json({k: v for k, v in span.items() if k != 'text'}))]
        if record['decision']:
            lines += ['', '사람의 저장된 메모:', quote(record['decision']['note'])]
    lines += ['', '## 비교 조건과 한계', '', quote(preserved_json(inputs['comparability'])),
              '새 모델 호출·자동 합의/모순 판단·학계 전체의 추세/공백 판정은 수행하지 않았습니다.',
              '이 기록의 보존은 전체 리뷰의 과학적 검증이나 채택이 아닙니다.', '']
    return '\n'.join(lines)
