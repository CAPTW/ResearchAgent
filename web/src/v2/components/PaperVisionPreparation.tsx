import { useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../../lib/api";
import { getPdfExtractions, type LocalPdf } from "../../lib/reviewPreparation";
import { createVision, readCreatedVision, readVision, readVisionPdfs, type VisionRequest } from "../../lib/reviewVision";
import { V2Button } from "../V2Primitives";

const message = (error: unknown) => error instanceof Error ? error.message : String(error);
export function VisionPages({ value }: { value: unknown }) {
  const vision = readVision(value);
  if (!vision) return <p role="alert">보존된 페이지 이미지 정보를 확인할 수 없습니다.</p>;
  return <section aria-label="보존된 원본 페이지와 정상 텍스트">
    <p>원본 PDF {vision.document_page_count}페이지 중 {vision.pages.map(page => page.page_number).join(", ")}페이지를 준비했습니다. 전체 문서 검토 완료를 뜻하지 않습니다.</p>
    <p>페이지 이미지를 정상 추출 텍스트와 함께 읽습니다. 손상·빈 텍스트는 제외하며, 이미지의 판독 가능 여부는 실제 검토 시 확인해야 합니다.</p>
    {vision.pages.map(page => <details key={page.page_number}><summary>원본 {page.page_number}페이지 · {page.text_status === "AVAILABLE" ? `텍스트 ${Array.from(page.text).length}자 + 이미지` : "이미지로 검토 · 추출 텍스트 제외"}</summary>
      <img src={`data:image/png;base64,${page.image_base64}`} alt={`검토 입력 원본 PDF ${page.page_number}페이지`} style={{ maxWidth: "100%", height: "auto" }}/>
      {page.text ? <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{page.text}</pre> : <p>텍스트 제외 이유: {page.text_status}. OCR 결과로 대체하지 않았습니다.</p>}
      <p>이미지 {page.width} × {page.height} · SHA-256: {page.image_sha256}</p>
    </details>)}
  </section>;
}

export function PaperVisionPreparation({ root, preferredAttachmentId, onPrepared }: { root: string; preferredAttachmentId?: string; onPrepared: (id: string) => void }) {
  const id = useId(), alive = useRef(true), locked = useRef(false);
  const [opened, setOpened] = useState(false), [pdfs, setPdfs] = useState<LocalPdf[]>([]), [selected, setSelected] = useState("");
  const [first, setFirst] = useState("1"), [last, setLast] = useState("1"), [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(false), [saving, setSaving] = useState(false), [error, setError] = useState("");
  const [pending, setPending] = useState<VisionRequest | null>(null), [fresh, setFresh] = useState(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    if (!opened) return;
    let cancelled = false; setLoading(true); setFresh(false); setError("");
    void getPdfExtractions(root).then(value => {
      const items = readVisionPdfs(value);
      if (!cancelled) { setPdfs(items); setSelected(current => current || String(Math.max(0, items.findIndex(p => p.attachment_id === preferredAttachmentId)))); setFresh(true); }
    }).catch(reason => { if (!cancelled) setError(message(reason)); }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [opened, root, preferredAttachmentId, revision]);
  const pdf = pdfs[Number(selected)], start = Number(first), end = Number(last);
  const valid = fresh && pdf && /^\d+$/.test(first) && /^\d+$/.test(last) && Number.isSafeInteger(start) && Number.isSafeInteger(end) && start >= 1 && end <= 2000 && end >= start && end - start < 4;
  async function save() {
    if (locked.current || (!pending && !valid)) return;
    const body = pending ?? { request_id: crypto.randomUUID(), run_id: pdf.run_id, paper_id: pdf.paper_id,
      expected_pdf_sha256: pdf.pdf_sha256, ...(pdf.attachment_id ? { attachment_id: pdf.attachment_id } : {}), first_page: start, last_page: end };
    locked.current = true; setSaving(true); setPending(body); setError("");
    try {
      const identity = readCreatedVision(await createVision(root, body), body);
      if (alive.current) { setPending(null); onPrepared(identity); }
    } catch (reason) {
      if (alive.current) { setError(message(reason)); if (reason instanceof ApiError && [400, 401, 403, 404, 409, 422].includes(reason.status)) { setPending(null); if ([404, 409].includes(reason.status)) setFresh(false); } }
    } finally { locked.current = false; if (alive.current) setSaving(false); }
  }
  return <details onToggle={event => { if (event.currentTarget.open) setOpened(true); }}><summary>원본 페이지 + 텍스트로 Vision 검토 준비</summary>{opened ? <>
    <p>추출 텍스트가 깨져도 원본 페이지로 준비할 수 있습니다. 한 번에 연속 1–4페이지를 직접 선택합니다. 저장 후 Codex 연결·승인을 확인하며, 이 버튼은 모델을 호출하지 않습니다.</p>
    <V2Button disabled={loading || saving || pending !== null} onClick={() => setRevision(v => v + 1)}>Vision용 PDF 목록 새로고침</V2Button>
    {loading ? <p role="status">PDF 출처 확인 중</p> : !pdfs.length ? <p>먼저 PDF를 반입하거나 첨부하세요.</p> : null}
    <fieldset disabled={loading || saving || pending !== null || !fresh}><legend>검토할 원본 페이지</legend>
      <label htmlFor={`${id}-pdf`}>PDF 출처</label><select id={`${id}-pdf`} value={selected} onChange={e => setSelected(e.target.value)}>{pdfs.map((p, i) => <option key={`${p.run_id}:${p.paper_id}:${p.attachment_id ?? p.pdf_sha256}`} value={i}>{p.paper_id} · {p.pdf_sha256.slice(0, 12)}</option>)}</select>
      <label htmlFor={`${id}-first`}>첫 페이지<input id={`${id}-first`} type="number" min="1" step="1" value={first} onChange={e => setFirst(e.target.value)}/></label>
      <label htmlFor={`${id}-last`}>마지막 페이지 (포함)<input id={`${id}-last`} type="number" min="1" step="1" value={last} onChange={e => setLast(e.target.value)}/></label>
    </fieldset>
    <V2Button disabled={saving || !pending && !valid} busy={saving} onClick={() => void save()}>{pending ? "같은 페이지 준비 요청 확인" : "페이지 이미지와 정상 텍스트 고정"}</V2Button>
    {pending && !saving ? <p>응답 미확정입니다. 자동 재시도하지 않으며 같은 요청으로 확인할 수 있습니다.</p> : null}
    {error ? <p role="alert">Vision 준비 오류: {error}</p> : null}
  </> : null}</details>;
}
