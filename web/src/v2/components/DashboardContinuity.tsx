import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { listPeriods, seoulTime, type PeriodList } from "../periodReviews";
import { analysisKey, useWorkspaceValue } from "../WorkspaceContinuity";
import { V2Button } from "../V2Primitives";

export function DashboardContinuity({ topicId, papersSearch }: { topicId: string; papersSearch: string }) {
  const [analysis] = useWorkspaceValue(analysisKey(topicId, "selected"), "");
  const [period] = useWorkspaceValue(`period:${topicId}:selected`, "");
  const [list, setList] = useState<PeriodList | null>(null), [error, setError] = useState(false), [revision, setRevision] = useState(0);
  useEffect(() => {
    let cancelled = false; setError(false); setList(null);
    void listPeriods(topicId).then(value => { if (!cancelled) setList(value); }, () => { if (!cancelled) setError(true); });
    return () => { cancelled = true; };
  }, [topicId, revision]);
  const paperParams = new URLSearchParams(papersSearch); paperParams.set("analysis", analysis);
  const reports = `/topics/${encodeURIComponent(topicId)}/reports`;
  return <section className="period-review-panel" aria-label="연구 이어서 읽기">
    <h2>이어서 읽기·검토</h2><p>같은 인증 세션의 선택과 미저장 메모를 이어갑니다. 새로고침·로그아웃 시 임시 입력은 사라집니다.</p>
    <div className="period-actions">{analysis ? <Link to={`/topics/${encodeURIComponent(topicId)}/papers?${paperParams}`}>선택한 분석 이어서 검토</Link> : <p>이 세션에서 선택한 분석이 없습니다.</p>}
      {period ? <Link to={`${reports}?period=${encodeURIComponent(period)}`}>선택한 기간 리뷰 이어서 읽기</Link> : null}<Link to={reports}>기간 리뷰 범위 살펴보기</Link></div>
    <h3>최근 보존 기간 리뷰</h3>
    {error ? <p role="status">기간 리뷰 목록을 확인하지 못했습니다. 비어 있는 것으로 판정하지 않았습니다.</p> : list?.total === 0 ? <p>보존한 기간 리뷰가 없습니다.</p> : null}
    <ul>{list?.items?.map(item => <li key={item.review_id}><Link to={`${reports}?period=${encodeURIComponent(item.review_id)}`}>{item.start_month} 포함 — {item.end_month} 제외 · {seoulTime(item.created_at)}</Link></li>)}</ul>
    <V2Button onClick={() => setRevision(v => v + 1)}>최근 기간 리뷰 다시 확인</V2Button>
  </section>;
}
