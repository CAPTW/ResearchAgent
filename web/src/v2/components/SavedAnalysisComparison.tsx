import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useOptionalAppearance } from "../AppearanceProvider";
import { formatTimestamp } from "../appearance";
import { V2Button } from "../V2Primitives";
import { getAnalysis, type SavedAnalysis } from "../savedAnalyses";
import { PaperBriefEvidence, PaperBriefInputScope, PaperBriefValue, PaperBriefStructuredValue, paperBriefFields } from "./PaperBrief";
import { commonAnalysisFields } from "../commonAnalysis";
import "./SavedAnalysisComparison.css";
import { useWorkspaceValue } from "../WorkspaceContinuity";

type Choice = { analysis_id: string; paper_id: string };
type Props = { topicId: string; currentId: string; reference: Choice | null; onClear: () => void };
type Snapshot = { pair: string; current: SavedAnalysis; reference: SavedAnalysis; readAt: string };
const decisions = { needs_review: "검토 필요", reviewed: "직접 확인함", rejected: "사용 보류" };
const origins: Record<string, string> = {
  FIXTURE_SYNTHETIC: "합성 시험 기록 · 실제 호출 아님",
  FIXTURE_SYNTHETIC_CAPTURE: "합성 실행의 앱 보존 사본 · 실제 호출 아님",
  MANUAL_IMPORT_UNVERIFIED: "수동 반입 · 실제 호출 미확인",
  LOCAL_APP_CAPTURE: "앱 보존 사본 · 모델 신원의 독립 검증 아님",
  PROVIDER_RESPONSE: "Provider 응답으로 기록됨 · 독립 검증 아님",
};

function HumanReview({ record }: { record: SavedAnalysis }) {
  const latest = record.latest_decision;
  const { preferences } = useOptionalAppearance();
  return latest ? <>
    <p>{decisions[latest.state] ?? "상태 미확인"} · {latest.actor_id}</p>
    <p>{formatTimestamp(latest.created_at, preferences.timeFormat, "ko-KR")}</p>
    <PaperBriefValue value={latest.note}/>
  </> : <p>아직 저장된 사람의 검토 없음</p>;
}

function ComparisonTable({ snapshot }: { snapshot: Snapshot }) {
  const { preferences } = useOptionalAppearance();
  const records = [snapshot.reference, snapshot.current];
  const time = (stamp: string) => formatTimestamp(stamp, preferences.timeFormat, "ko-KR");
  const row = (label: string, content: (record: SavedAnalysis) => ReactNode) => <tr key={label}>
    <th scope="row">{label}</th>{records.map(record => <td key={record.analysis_id}>{content(record)}</td>)}
  </tr>;
  return <>
    <p>비교 조회 완료: {time(snapshot.readAt)}. 각 분석을 따로 조회한 결과를 이 화면에 보관했습니다. 두 결과의 조회 시점은 다를 수 있습니다.</p>
    <p>저장된 해석과 사람의 판단을 나란히 읽습니다. 결과의 우열·과학적 지지를 판단하지 않으며 미저장 검토 메모는 포함하지 않습니다. 비교를 갱신해도 아래에서 편집 중인 메모는 바뀌지 않습니다.</p>
    <div className="saved-analysis-comparison-scroll" tabIndex={0} role="region" aria-label="분석 비교 표 · 좁은 화면에서는 좌우로 스크롤">
      <table>
        <caption>저장된 분석의 조건과 내용 비교</caption>
        <thead><tr><th scope="col">항목</th><th scope="col">기준 분석 · {snapshot.reference.receipt.paper_id}</th><th scope="col">현재 분석 · {snapshot.current.receipt.paper_id}</th></tr></thead>
        <tbody>
          {row("분석과 원래 출처", record => <><p>분석: {record.analysis_id}</p><p>원래 주제: {record.receipt.topic_id} · 실행: {record.receipt.run_id}</p><p>논문: {record.receipt.paper_id}</p><p>{origins[record.receipt.input_origin] ?? "출처 분류 미확인"}</p></>)}
          {row("저장·캡처 시각", record => <><p>앱 저장: {time(record.saved_at)}</p><p>캡처 기록값: {time(record.bundle.captured_at)}</p><p>반입일은 논문 출판일이 아닙니다.</p></>)}
          {row("요청 모델 · 기록값", record => <PaperBriefValue value={record.bundle.plan.contract.model}/>)}
          {row("보존 입력 범위", record => <PaperBriefInputScope scope={record.receipt.packet.input_scope} extraction={record.receipt.packet.source_extraction} preparation={record.receipt.packet.source_preparation}/>)}
          {commonAnalysisFields.slice(0, 3).map(([field, label]) => row(label, record => <PaperBriefStructuredValue value={record.receipt.draft[field]}/>))}
          {paperBriefFields.map(([field, label]) => row(label, record => <PaperBriefValue value={record.receipt.draft[field]}/>))}
          {row("저장된 사람의 최신 판단", record => <HumanReview record={record}/>)}
          {row("원문 발췌와 위치", record => <PaperBriefEvidence result={record.receipt.draft} scope={record.receipt.packet.input_scope} evidenceSpans={record.receipt.packet.evidence_spans}/>)}
        </tbody>
      </table>
    </div>
  </>;
}

/** Only explicit comparison reads two selected records; it never updates review drafts. */
export function SavedAnalysisComparison({ topicId, currentId, reference, onClear }: Props) {
  const titleId = useId();
  const pair = JSON.stringify([topicId, currentId, reference?.analysis_id ?? ""]);
  const activePair = useRef(pair); activePair.current = pair;
  const generation = useRef(0), busy = useRef(false);
  const [loading, setLoading] = useState(false), [error, setError] = useState("");
  const [snapshot, setSnapshot] = useWorkspaceValue<Snapshot | null>(`comparison:${pair}:snapshot`, null);
  const [visible, setVisible] = useWorkspaceValue(`comparison:${pair}:visible`, false);
  useEffect(() => {
    generation.current++; busy.current = false;
    setLoading(false); setError("");
    return () => { generation.current++; busy.current = false; };
  }, [pair]);
  const validPair = !!currentId && !!reference && currentId !== reference.analysis_id;
  const load = async () => {
    if (!validPair || !reference || busy.current) return;
    const epoch = ++generation.current;
    busy.current = true; setLoading(true); setError(""); setVisible(true);
    try {
      const [left, right] = await Promise.all([getAnalysis(topicId, reference.analysis_id), getAnalysis(topicId, currentId)]);
      if (epoch !== generation.current || pair !== activePair.current) return;
      if (left.topic_id !== topicId || right.topic_id !== topicId || left.analysis_id !== reference.analysis_id || right.analysis_id !== currentId) throw new Error("comparison identity mismatch");
      setSnapshot({ pair, reference: left, current: right, readAt: new Date().toISOString() });
    } catch {
      if (epoch === generation.current && pair === activePair.current) setError("두 분석을 확인하지 못했습니다. 기존 비교가 있으면 이전 조회 사본을 유지합니다. 비교 갱신으로 다시 확인하세요.");
    } finally {
      if (epoch === generation.current && pair === activePair.current) { busy.current = false; setLoading(false); }
    }
  };
  const shown = visible && snapshot?.pair === pair ? snapshot : null;
  return <section className="saved-analysis-comparison paper-brief" aria-labelledby={titleId}>
    <h4 id={titleId}>저장된 분석 비교</h4>
    <p>{reference ? `기준 분석: ${reference.paper_id} · ${reference.analysis_id}` : "목록에서 비교 기준을 선택하고 다른 분석을 상세로 여세요."}</p>
    {reference && currentId === reference.analysis_id ? <p>같은 분석은 비교할 수 없습니다. 다른 분석을 상세로 여세요.</p> : null}
    <V2Button type="button" disabled={!validPair || loading} onClick={() => void load()}>{snapshot?.pair === pair ? "비교 갱신" : "두 분석 비교"}</V2Button>
    {reference ? <V2Button type="button" onClick={onClear}>비교 기준 해제</V2Button> : null}
    {shown ? <V2Button type="button" onClick={() => setVisible(false)}>비교 접기</V2Button> : snapshot?.pair === pair ? <V2Button type="button" onClick={() => setVisible(true)}>이전 비교 다시 보기</V2Button> : null}
    {loading ? <p role="status">선택한 두 분석 확인 중. 이미 표시된 표는 이전 조회 사본입니다.</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    {shown ? <ComparisonTable snapshot={shown}/> : null}
  </section>;
}
