import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { fetchJson, getApiBase } from "../../lib/api";
import { V2Button } from "../V2Primitives";

type Observation = { item_id: string; title: string; authors: string[]; source_url: string; provider: string;
  native_id: string | null; doi: string | null; version: string | null; published: string | null; sha256: string; bytes: number;
  association_issue: "none_observed" | "mismatch" | "ambiguous" };
type Item = { observation: Observation; pdf: { sha256: string; bytes: number; pages: number } | null;
  saved: { run_id: string; paper_version_id: string; canonical_paper_id: string; attachment_id: string } | null; error: string | null };
type Batch = { schema_version: "BROWSER_IMPORT_V1"; batch_id: string; topic_id: string; preview_digest: string;
  acquisition_mode: "browser_ui_observation"; external_ai_state: "NOT_SENT"; items: Item[] };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const hash = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const identifier = (value: unknown): value is string => typeof value === "string" && /^[A-Za-z0-9_-]{1,100}$/.test(value);
const nullableText = (value: unknown) => value === null || typeof value === "string";
function stableSource(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try { const url = new URL(value); return url.protocol === "https:" && !url.username && !url.password && !url.hash; } catch { return false; }
}
export function readBrowserImport(value: unknown, topic: string): Batch {
  const invalid = () => { throw new Error("요청한 주제의 반입 기록을 확인하지 못했습니다."); };
  if (!object(value) || value.schema_version !== "BROWSER_IMPORT_V1" || value.topic_id !== topic
    || typeof value.batch_id !== "string" || !/^bi_[a-f0-9]{64}$/.test(value.batch_id) || !hash(value.preview_digest)
    || value.acquisition_mode !== "browser_ui_observation" || value.external_ai_state !== "NOT_SENT"
    || !Array.isArray(value.items) || !value.items.length || value.items.length > 10) return invalid();
  const ids = new Set<string>();
  for (const item of value.items) {
    if (!object(item) || !object(item.observation) || !nullableText(item.error)) return invalid();
    const o = item.observation;
    if (!identifier(o.item_id) || ids.has(o.item_id) || typeof o.title !== "string" || !o.title.trim()
      || !Array.isArray(o.authors) || o.authors.some(a => typeof a !== "string") || !stableSource(o.source_url)
      || typeof o.provider !== "string" || ![o.native_id, o.doi, o.version, o.published].every(nullableText)
      || !hash(o.sha256) || !Number.isSafeInteger(o.bytes) || Number(o.bytes) < 1
      || !["none_observed", "mismatch", "ambiguous"].includes(String(o.association_issue))) return invalid();
    ids.add(o.item_id);
    if (item.pdf !== null && (!object(item.pdf) || item.pdf.sha256 !== o.sha256 || item.pdf.bytes !== o.bytes
      || !Number.isSafeInteger(item.pdf.pages) || Number(item.pdf.pages) < 1)) return invalid();
    if (item.saved !== null && (!object(item.saved) || item.pdf === null || o.association_issue !== "none_observed"
      || !identifier(item.saved.run_id) || !identifier(item.saved.paper_version_id) || !identifier(item.saved.canonical_paper_id)
      || typeof item.saved.attachment_id !== "string" || !/^pdfa_[a-f0-9]{64}$/.test(item.saved.attachment_id))) return invalid();
  }
  return value as unknown as Batch;
}

export function BrowserImportWorkspace({ topicId, onSaved }: { topicId: string; onSaved?: () => Promise<void> }) {
  const root = `/api/topics/${encodeURIComponent(topicId)}/browser-imports`;
  const [batches, setBatches] = useState<Batch[]>([]), [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true), [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [selection, setSelection] = useState<Record<string, string[]>>({});
  const locked = useRef(false), alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    let cancelled = false; setLoading(true); setError("");
    fetchJson<unknown>(root).then(value => {
      if (!object(value) || !Array.isArray(value.batches)) throw new Error("반입 목록을 확인하지 못했습니다.");
      const next = value.batches.map(batch => readBrowserImport(batch, topicId));
      if (new Set(next.map(b => b.batch_id)).size !== next.length) throw new Error("중복된 반입 기록입니다.");
      if (!cancelled) {
        setBatches(next); setUncertain(false);
        setSelection(Object.fromEntries(next.map(batch => [batch.batch_id, batch.items.filter(i => i.pdf && !i.saved && i.observation.association_issue === "none_observed").map(i => i.observation.item_id)])));
      }
    }).catch(() => { if (!cancelled) setError("반입 목록을 확인하지 못했습니다. 저장된 결과를 새로고침하세요."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [root, topicId, revision]);
  async function confirm(batch: Batch) {
    const ids = selection[batch.batch_id] ?? [];
    if (locked.current || loading || uncertain || !ids.length) return;
    locked.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const value = await fetchJson<unknown>(`${root}/${batch.batch_id}/confirm`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preview_digest: batch.preview_digest, item_ids: ids, identity_confirmed: true }) });
      const saved = readBrowserImport(value, topicId);
      if (saved.batch_id !== batch.batch_id || saved.preview_digest !== batch.preview_digest) throw new Error("다른 반입 응답");
      if (!alive.current) return;
      setBatches(current => current.map(b => b.batch_id === saved.batch_id ? saved : b));
      const failed = saved.items.filter(i => ids.includes(i.observation.item_id) && !i.saved);
      setSelection(current => ({ ...current, [batch.batch_id]: failed.map(i => i.observation.item_id) }));
      setNotice(failed.length ? `${ids.length - failed.length}편 연결, ${failed.length}편 보류. 성공한 논문은 다시 저장하지 않습니다.` : `${ids.length}편을 연결했습니다. 본문 추출·AI 실행은 시작하지 않았습니다.`);
      await onSaved?.();
    } catch { if (alive.current) { setUncertain(true); setError("저장 응답을 확인하지 못했습니다. 재요청 전에 반입 목록을 새로고침하세요."); } }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  return <section aria-label="브라우저 논문 일괄 반입">
    <p>에이전트가 받은 PDF와 서지정보를 함께 확인합니다. 출처 관측과 파일 유효성은 논문 일치의 독립 검증이 아닙니다.</p>
    <V2Button disabled={loading || busy} onClick={() => setRevision(r => r + 1)}>반입 목록 새로고침</V2Button>
    {loading ? <p role="status">반입 목록 확인 중</p> : !error && !batches.length ? <p>대기 중인 반입이 없습니다. 에이전트에게 논문 수집과 일괄 반입을 요청하세요.</p> : null}
    {batches.map(batch => <section key={batch.batch_id} aria-label={`반입 ${batch.batch_id}`}>
      <ul>{batch.items.map(item => { const o = item.observation, eligible = item.pdf && !item.saved && o.association_issue === "none_observed";
        return <li key={o.item_id}>
          <label><input type="checkbox" aria-label={`${o.title} 반입 선택`} checked={(selection[batch.batch_id] ?? []).includes(o.item_id)} disabled={!eligible || loading || busy || uncertain}
            onChange={event => setSelection(current => ({ ...current, [batch.batch_id]: event.target.checked ? [...(current[batch.batch_id] ?? []), o.item_id] : (current[batch.batch_id] ?? []).filter(id => id !== o.item_id) }))}/>{o.title}</label>
          <p>{o.authors.join(", ")} · {o.published ?? "발행일 미확인"} · {o.version ?? "판본 미확인"}</p>
          <p>DOI: {o.doi ?? "미확인"} · 출처 ID: {o.native_id ?? "미확인"}</p>
          <a href={o.source_url} target="_blank" rel="noreferrer">출처 페이지</a>
          {item.pdf ? <><p>PDF 확인됨 · {item.pdf.pages}쪽 · {item.pdf.bytes.toLocaleString("ko-KR")}바이트</p>
            <a href={`${getApiBase()}${root}/${batch.batch_id}/items/${o.item_id}/pdf`} target="_blank" rel="noreferrer">PDF 대조하기</a></> : <p>PDF 반입 대기</p>}
          {o.association_issue !== "none_observed" ? <p>논문 연결 확인 필요 · 이 항목은 보류됩니다.</p> : null}
          {item.error ? <p role="alert">이 항목의 저장을 완료하지 못했습니다. 원인을 확인한 뒤 명시적으로 다시 요청하세요.</p> : null}
          {item.saved ? <p>연결됨 · <Link to={`/topics/${encodeURIComponent(topicId)}/papers?paper=${encodeURIComponent(item.saved.paper_version_id)}&attachment=${encodeURIComponent(item.saved.attachment_id)}`}>이 PDF로 본문 검토 준비</Link></p> : null}
        </li>;
      })}</ul>
      <p>선택한 논문과 PDF의 제목·저자·판본을 대조한 뒤 연결하세요. 모델 호출과 Journal 채택은 별도입니다.</p>
      <V2Button disabled={loading || busy || uncertain || !(selection[batch.batch_id]?.length)} busy={busy} onClick={() => void confirm(batch)}>선택한 {selection[batch.batch_id]?.length ?? 0}편의 논문·PDF 연결 확인</V2Button>
    </section>)}
    {error ? <p role="alert">{error}</p> : null}{notice ? <p role="status">{notice}</p> : null}
  </section>;
}
