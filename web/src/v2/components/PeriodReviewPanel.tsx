import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../lib/api";
import { listSnapshots, type SnapshotList } from "../../lib/temporalMemory";
import { getAnalyses, type AnalysisList } from "../savedAnalyses";
import { getPeriod, initialPeriodQuery, listPeriods, periodExportUrl, preservePeriod, previewPeriod, seoulTime, type PeriodCommand, type PeriodList, type PeriodPreview, type PeriodQuery, type PeriodRecord } from "../periodReviews";
import { useWorkspaceValue } from "../WorkspaceContinuity";
import { PaperBrief } from "./PaperBrief";
import { V2Button } from "../V2Primitives";
import "./PeriodReviewPanel.css";

function Reading({ value }: { value: PeriodPreview | PeriodRecord }) {
  const s = value.summary, q = value.inputs.query, scope = value.inputs.scope, change = s.library_change;
  return <article className="period-reading" aria-label="기간 리뷰 읽기">
    <h3>{q.start_month} 포함 — {q.end_month} 제외</h3>
    <p>{"created_at" in value ? `보존 시각: ${seoulTime(value.created_at)}` : `미리보기 관측: ${seoulTime(value.observed_at)}`}</p>
    <h4>범위와 누락</h4>
    <p>검색 필터: {q.query || "전체 로컬 범위"} · 출처 필터: {q.providers.join(", ") || "전체"}</p>
    <dl className="period-counts">
      <div><dt>범위 고유 논문</dt><dd>{s.scope_papers}편</dd></div><div><dt>논문 버전</dt><dd>{s.scope_versions}개</dd></div>
      <div><dt>기간 내 논문</dt><dd>{s.period_papers}편</dd></div><div><dt>날짜 미확인 논문</dt><dd>{s.unknown_date_papers}편</dd></div>
      <div><dt>잘못된 날짜 버전</dt><dd>{s.invalid_date_versions}개</dd></div><div><dt>기간 밖 논문</dt><dd>{s.outside_period_papers}편</dd></div>
      <div><dt>필터로 제외한 논문</dt><dd>{s.filtered_out_papers}편</dd></div><div><dt>선택 분석 / 미연결 분석</dt><dd>{s.selected_analyses} / {s.unlinked_analyses}개</dd></div>
    </dl>
    <p>검토율: {s.analysis_coverage.denominator === 0 ? "분모가 없어 계산하지 않음" : "논문 연결이 확인되지 않아 계산하지 않음"}. 논문 분모 {s.analysis_coverage.denominator}편 · 검증된 분석 분자 미확인.</p>
    <p>출판월은 범위에 든 버전의 published 중 가장 이른 기록 월입니다. 원출판월을 독립 검증한 값이 아니며 갱신일·실행일을 대신 넣지 않습니다.</p>
    <h4>로컬에서 관측한 변화</h4>
    {change.state === "OBSERVED_PAIR" ? <><p>{seoulTime(change.observed_from)} → {seoulTime(change.observed_to)}</p><p>추가 {change.added}편 · 제외 {change.removed}편</p></> : <p>두 경계 스냅샷을 선택하지 않았습니다. 라이브러리 증감과 증가율은 계산하지 않습니다.</p>}
    <p>스냅샷은 전체 주제의 두 실제 관측 사이 변화입니다. 실제 반입 시각이나 위 출판 기간과 일치하는 흐름을 뜻하지 않습니다. 경계 밖의 변화와 동일 검색 범위는 미확인입니다.</p>
    <h4>기록된 출판월 분포</h4>
    {s.publication_months.length ? <table><caption>기간 내 고유 논문 {s.period_papers}편의 출판월</caption><thead><tr><th scope="col">월</th><th scope="col">논문 수</th></tr></thead><tbody>{s.publication_months.map(row => <tr key={row.month}><th scope="row">{row.month}</th><td>{row.papers}편</td></tr>)}</tbody></table> : <p>이 범위에서 집계할 출판월이 없습니다. 학계 전체의 무발표를 뜻하지 않습니다.</p>}
    <h4>비교 조건</h4>
    <p>{s.comparability.state === "NO_REFERENCE" ? "비교 기준 리뷰 없음" : s.comparability.state === "CONDITIONS_MATCH" ? "기록된 집계 조건 일치 · 학계 전체 추세로 일반화하지 않음" : "조건이 다르거나 미확인되어 같은 추세로 합치지 않음"}</p>
    {s.comparability.reasons.length ? <ul>{s.comparability.reasons.map(reason => <li key={reason}>{({ current_search_scope_unknown: "현재 범위의 과거 검색식·출처 미확인", reference_search_scope_unknown: "기준 범위의 과거 검색식·출처 미확인", search_scopes_changed: "검색 범위 변경", query: "검색 필터 변경", providers: "출처 필터 변경", date_basis: "날짜 기준 변경", denominator_rule: "분모 규칙 변경", classification_version: "분류 기준 변경", formula_version: "계산 공식 변경" } as Record<string, string>)[reason] ?? reason}</li>)}</ul> : null}
    <p>과거 검색 조건: {scope.search_scope_state === "RECORDED" ? "실행 기록에 보존됨" : "미확인 · 현재 주제 설정으로 대체하지 않음"}. 분류기: {scope.classification_version === "NOT_USED" ? "사용하지 않음" : scope.classification_version}.</p>
    <details><summary>고정된 검색 기록·집계 기준</summary><pre>{JSON.stringify(scope, null, 2)}</pre></details>
    <h4>선택 분석의 논점·한계·질문</h4>
    {!value.inputs.analyses.length ? <p>선택한 보존 분석이 없습니다.</p> : value.inputs.analyses.map(item => <section key={item.analysis_id}>
      <h5>{item.receipt.paper_id}</h5><p>미연결 개인 분석 · {item.analysis_id}</p>
      <PaperBrief result={item.receipt.draft} scope={item.receipt.packet.input_scope} extraction={item.receipt.packet.source_extraction} preparation={item.receipt.packet.source_preparation} evidenceSpans={item.receipt.packet.evidence_spans} inputOrigin={item.input_origin}/>
      <p>사람의 검토: {item.decision?.state === "reviewed" ? "직접 확인함" : "아직 직접 확인되지 않음"}</p><p className="period-prose">{item.decision?.note || "저장된 사람 메모 없음"}</p>
      <details><summary>보존 발췌와 원문 위치</summary><p>응답 전체의 근거 집합입니다. 현재 원문 접근과 문장별 뒷받침은 미확인입니다.</p>{item.receipt.packet.evidence_spans.map(span => <div key={span.span_id}><strong>{span.span_id}</strong><blockquote className="period-prose">{span.text}</blockquote><p>기록 위치: {JSON.stringify(span.locator ?? "없음")}</p></div>)}</details>
    </section>)}
    <p>계산된 수량, 저장된 모델 해석, 사람의 검토를 구별합니다. 보존은 과학적 검증이나 채택이 아닙니다. 새로운 합의·모순·전역 연구 공백을 추론하지 않습니다.</p>
  </article>;
}

type SaveState = { attempt: PeriodCommand | null; busy: boolean; error: string };
export function PeriodReviewPanel({ topicId, initialId, onSelect, onOpenInsights }: { topicId: string; initialId?: string; onSelect?: (id: string) => void; onOpenInsights?: () => void }) {
  const [query, setQuery] = useWorkspaceValue<PeriodQuery>(`period:${topicId}:query`, initialPeriodQuery());
  const [selected, setSelected] = useWorkspaceValue(`period:${topicId}:selected`, initialId ?? "");
  const [save, setSave] = useWorkspaceValue<SaveState>(`period:${topicId}:save`, { attempt: null, busy: false, error: "" });
  const [preview, setPreview] = useState<PeriodPreview | null>(null), [record, setRecord] = useState<PeriodRecord | null>(null);
  const [list, setList] = useState<PeriodList | null>(null), [analyses, setAnalyses] = useState<AnalysisList | null>(null), [snapshots, setSnapshots] = useState<SnapshotList | null>(null);
  const [page, setPage] = useState(1), [analysisPage, setAnalysisPage] = useState(1), [snapshotPage, setSnapshotPage] = useState(1), [revision, setRevision] = useState(0);
  const [errors, setErrors] = useState<Record<string, string>>({}), [previewBusy, setPreviewBusy] = useState(false);
  const selectCallback = useRef(onSelect); selectCallback.current = onSelect;
  const epoch = useRef(0), alive = useRef(true), lock = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; epoch.current++; }; }, []);
  useEffect(() => { if (initialId) setSelected(initialId); }, [initialId, setSelected]);
  useEffect(() => {
    let cancelled = false; setErrors(old => ({ ...old, list: "" }));
    void listPeriods(topicId, page).then(rows => { if (!cancelled) setList(rows); }, () => { if (!cancelled) setErrors(old => ({ ...old, list: "기간 리뷰 목록을 확인하지 못했습니다. 이전 목록이 있으면 그대로 표시합니다." })); });
    return () => { cancelled = true; };
  }, [topicId, page, revision]);
  useEffect(() => {
    let cancelled = false; setAnalyses(null); setErrors(old => ({ ...old, analyses: "" }));
    void getAnalyses(topicId, analysisPage).then(rows => { if (!cancelled) setAnalyses(rows); }, () => { if (!cancelled) setErrors(old => ({ ...old, analyses: "분석 선택 목록을 확인하지 못했습니다. 선택한 ID는 유지됩니다." })); });
    return () => { cancelled = true; };
  }, [topicId, analysisPage, revision]);
  useEffect(() => {
    let cancelled = false; setSnapshots(null); setErrors(old => ({ ...old, snapshots: "" }));
    void listSnapshots(topicId, snapshotPage).then(rows => { if (!cancelled) setSnapshots(rows); }, () => { if (!cancelled) setErrors(old => ({ ...old, snapshots: "스냅샷 목록을 확인하지 못했습니다. 관측 경계를 임의로 채우지 않습니다." })); });
    return () => { cancelled = true; };
  }, [topicId, snapshotPage, revision]);
  useEffect(() => {
    let cancelled = false; setRecord(null); setErrors(old => ({ ...old, detail: "" }));
    if (selected) void getPeriod(topicId, selected).then(value => {
      if (value.topic_id !== topicId || value.review_id !== selected) throw new Error("record identity mismatch");
      if (!cancelled) setRecord(value);
    }).catch(() => { if (!cancelled) setErrors(old => ({ ...old, detail: "요청한 기간 리뷰를 열 수 없습니다. 다른 기록으로 대체하지 않았습니다." })); });
    return () => { cancelled = true; };
  }, [topicId, selected, revision]);
  const patch = (value: Partial<PeriodQuery>) => { epoch.current++; setPreviewBusy(false); setQuery(old => ({ ...old, ...value })); };
  const stale = !!preview && JSON.stringify(preview.inputs.query) !== JSON.stringify(query);
  async function inspect() {
    const request = ++epoch.current; setPreviewBusy(true); setErrors(old => ({ ...old, preview: "" }));
    try {
      const value = await previewPeriod(topicId, query);
      if (value.inputs.topic_id !== topicId) throw new Error("preview topic mismatch");
      if (alive.current && request === epoch.current) setPreview(value);
    } catch { if (alive.current && request === epoch.current) setErrors(old => ({ ...old, preview: "현재 범위 미리보기를 확인하지 못했습니다. 보이는 결과는 이전 조회입니다." })); }
    finally { if (alive.current && request === epoch.current) setPreviewBusy(false); }
  }
  async function preserve() {
    if (lock.current || save.busy || (!save.attempt && (!preview || stale || !preview.can_preserve || !!errors.preview))) return;
    const command = save.attempt ?? { request_id: crypto.randomUUID(), query: preview!.inputs.query, expected_input_digest: preview!.input_digest };
    lock.current = true; setSave({ attempt: command, busy: true, error: "" });
    try {
      const value = await preservePeriod(topicId, command);
      if (value.topic_id !== topicId || value.command.request_id !== command.request_id || value.input_digest !== command.expected_input_digest) throw new Error("preservation acknowledgement mismatch");
      setSave({ attempt: null, busy: false, error: "" }); setSelected(value.review_id);
      if (alive.current) { setRecord(value); setRevision(v => v + 1); selectCallback.current?.(value.review_id); }
    } catch (e) {
      const refused = e instanceof ApiError && [409, 422].includes(e.status);
      setSave({ attempt: refused ? null : command, busy: false, error: refused ? "보존이 거부되었습니다. 범위·최신 검토를 확인하고 미리보기를 다시 읽으세요." : "저장 결과를 확인하지 못했습니다. 같은 요청으로 재시도하면 중복 보존되지 않습니다." });
      if (refused && alive.current) { setPreview(null); }
    } finally { lock.current = false; }
  }
  const choose = (id: string) => { setSelected(id); selectCallback.current?.(id); };
  return <section className="period-review-panel" aria-label="기간 리뷰">
    <h2>기간 리뷰</h2>{onOpenInsights ? <V2Button onClick={onOpenInsights}>Insights에서 스냅샷·정책 이력 확인</V2Button> : null}<p>로컬 라이브러리의 범위와 보존 분석을 함께 읽습니다. 조회는 저장·스냅샷 생성·모델 호출을 실행하지 않습니다.</p>
    <fieldset disabled={save.busy || !!save.attempt}><legend>리뷰 범위</legend><div className="period-controls">
      <label>시작 월 (포함)<input aria-label="시작 월 (포함)" type="month" value={query.start_month} onChange={e => patch({ start_month: e.target.value })}/></label>
      <label>종료 월 (제외)<input aria-label="종료 월 (제외)" type="month" value={query.end_month} onChange={e => patch({ end_month: e.target.value })}/></label>
      <label>기간 리뷰 검색<input aria-label="기간 리뷰 검색" value={query.query} maxLength={500} onChange={e => patch({ query: e.target.value })}/></label>
      <label>출처 필터 (쉼표 구분)<input aria-label="출처 필터 (쉼표 구분)" value={query.providers.join(",")} onChange={e => patch({ providers: e.target.value.split(",").filter(Boolean).sort() })}/></label>
    </div>
    <details><summary>분석 선택 · {query.analysis_ids.length}개 / 최대 20개</summary><p>개인 보존 분석이며 논문 ID·제목만으로 라이브러리에 연결하지 않습니다. 보존할 문장은 먼저 분석 화면에서 직접 검토해 주세요.</p>
      {analyses?.items.map(item => <label className="period-choice" key={item.analysis_id}><input type="checkbox" checked={query.analysis_ids.includes(item.analysis_id)} disabled={!query.analysis_ids.includes(item.analysis_id) && query.analysis_ids.length >= 20} onChange={e => patch({ analysis_ids: e.target.checked ? [...query.analysis_ids, item.analysis_id].sort() : query.analysis_ids.filter(id => id !== item.analysis_id) })}/>{item.paper_id} · {item.latest_decision?.state === "reviewed" ? "직접 확인함" : "검토 필요"} · {item.analysis_id}</label>)}
      {analyses?.total === 0 ? <p>저장된 분석이 없습니다.</p> : null}
      <V2Button disabled={analysisPage === 1} onClick={() => setAnalysisPage(v => v - 1)}>이전 분석 선택</V2Button><span>{analysisPage} 페이지</span><V2Button disabled={!analyses || analysisPage * analyses.limit >= analyses.total} onClick={() => setAnalysisPage(v => v + 1)}>다음 분석 선택</V2Button>
      {query.analysis_ids.length ? <p>선택된 ID: {query.analysis_ids.join(", ")} <V2Button onClick={() => patch({ analysis_ids: [] })}>분석 선택 해제</V2Button></p> : null}
    </details>
    <details><summary>두 스냅샷의 라이브러리 변화 (선택)</summary><p>시작·종료 모두 선택해야 합니다. 출판 기간과 별도의 실제 관측 구간입니다.</p>
      {(["from_snapshot_id", "to_snapshot_id"] as const).map((key, i) => <label key={key}>{i ? "종료 스냅샷" : "시작 스냅샷"}<select aria-label={i ? "종료 스냅샷" : "시작 스냅샷"} value={query[key] ?? ""} onChange={e => patch({ [key]: e.target.value || null })}><option value="">선택 안 함</option>{query[key] && !snapshots?.items.some(s => s.snapshot_id === query[key]) ? <option value={query[key]!}>{query[key]} · 현재 목록 밖</option> : null}{snapshots?.items.map(s => <option key={s.snapshot_id} value={s.snapshot_id}>{seoulTime(s.created_at)} · {s.paper_count}편 · {s.snapshot_id.slice(-10)}</option>)}</select></label>)}
      <V2Button disabled={snapshotPage === 1} onClick={() => setSnapshotPage(v => v - 1)}>이전 스냅샷 선택</V2Button><V2Button disabled={!snapshots || snapshotPage * snapshots.pageSize >= snapshots.total} onClick={() => setSnapshotPage(v => v + 1)}>다음 스냅샷 선택</V2Button>
    </details>
    <label>비교 기준 기간 리뷰<select aria-label="비교 기준 기간 리뷰" value={query.reference_id ?? ""} onChange={e => patch({ reference_id: e.target.value || null })}><option value="">기준 없음</option>{query.reference_id && !list?.items.some(x => x.review_id === query.reference_id) ? <option value={query.reference_id}>{query.reference_id}</option> : null}{list?.items.map(x => <option key={x.review_id} value={x.review_id}>{x.start_month} — {x.end_month} · {seoulTime(x.created_at)}</option>)}</select></label>
    </fieldset>
    <div className="period-actions"><V2Button disabled={previewBusy || save.busy || !!save.attempt} onClick={() => void inspect()}>기간 리뷰 미리보기</V2Button><V2Button disabled={previewBusy || save.busy || (!save.attempt && (!preview || stale || !preview.can_preserve || !!errors.preview))} onClick={() => void preserve()}>{save.attempt ? "같은 기간 리뷰 보존 재시도" : "기간 리뷰 보존"}</V2Button><V2Button disabled={save.busy} onClick={() => setRevision(v => v + 1)}>기간 리뷰 목록 새로고침</V2Button></div>
    {previewBusy ? <p role="status">범위 확인 중 · 기존 결과는 이전 조회입니다.</p> : null}
    {stale ? <p role="status">범위가 바뀌었습니다. 아래 미리보기는 이전 조회이며 보존할 수 없습니다.</p> : null}
    {preview && !preview.can_preserve ? <p role="status">미검토 분석 {preview.summary.unreviewed_analyses}개가 있습니다. 최신 사람 검토 후 다시 미리보기 하세요.</p> : null}
    {Object.entries(errors).filter(([, message]) => message).map(([key, message]) => <p role="alert" key={key}>{message}</p>)}{save.error ? <p role="alert">{save.error}</p> : null}
    {save.attempt && !save.busy ? <V2Button onClick={() => { setSave({ attempt: null, busy: false, error: "재시도 입력을 해제했습니다. 서버 기록은 삭제하지 않았습니다. 목록에서 결과를 확인하세요." }); setRevision(v => v + 1); }}>보존 재시도 입력 해제</V2Button> : null}
    {preview ? <section aria-label="기간 리뷰 미리보기 결과"><h3>미리보기 · 아직 보존되지 않음</h3><Reading value={preview}/></section> : null}
    <h3>보존한 기간 리뷰</h3>{list?.total === 0 ? <p>보존한 기간 리뷰가 없습니다.</p> : null}
    <ul>{list?.items.map(item => <li key={item.review_id}><V2Button aria-pressed={selected === item.review_id} onClick={() => choose(item.review_id)}>기간 리뷰 열기 · {item.start_month} — {item.end_month} · {seoulTime(item.created_at)}</V2Button></li>)}</ul>
    <V2Button disabled={page === 1} onClick={() => setPage(v => v - 1)}>이전 기간 리뷰</V2Button><span>{page} 페이지</span><V2Button disabled={!list || page * list.limit >= list.total} onClick={() => setPage(v => v + 1)}>다음 기간 리뷰</V2Button>
    {record ? <section aria-label="보존한 기간 리뷰 상세"><p>고정 기록: {record.review_id}</p><div className="period-actions"><a href={periodExportUrl(topicId, record.review_id, "markdown")} download>기간 리뷰 Markdown 내보내기</a><a href={periodExportUrl(topicId, record.review_id, "json")} download>기간 리뷰 JSON 내보내기</a></div><Reading value={record}/></section> : null}
  </section>;
}
