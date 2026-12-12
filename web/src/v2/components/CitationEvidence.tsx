import { useEffect, useId, useRef, useState } from "react";
import { fetchPagePng } from "../../lib/api";
import type { JournalCitation } from "../../lib/localSynthesis";
import { EvidenceText } from "./EvidenceText";
import "./CitationEvidence.css";

type ImageInfo = NonNullable<JournalCitation["image"]>;
const sha = (value: unknown) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const positive = (n: number, limit: number) => Number.isSafeInteger(n) && n > 0 && n <= limit;
const status = {
  AVAILABLE: "추출 텍스트와 페이지 이미지",
  INVALID_CHARACTERS: "텍스트 추출 오류 · 페이지 이미지로 검토",
  EMPTY: "추출된 텍스트 없음 · 페이지 이미지로 검토",
  EXTRACTION_FAILED: "텍스트 추출 실패 · 페이지 이미지로 검토",
  TEXT_LIMIT_EXCEEDED: "텍스트 길이 제한 초과 · 페이지 이미지로 검토",
};

function metadata(citation: JournalCitation) {
  const image = citation.image;
  const source = citation.source_preparation;
  const total = source?.schema_version === "REVIEW_PREPARATION_BINDING_V4" ? source.vision?.document_page_count : undefined;
  if (citation.kind !== "review_input_image" || !image || image.mime_type !== "image/png"
      || !sha(image.image_sha256) || !sha(citation.original_pdf_sha256)
      || (total !== undefined && !positive(total, 2000)) || !positive(image.page_number, total ?? 2000)
      || !positive(image.image_bytes, 2000000) || !positive(image.width, 2048) || !positive(image.height, 2048)
      || !Object.hasOwn(status, image.text_status) || (image.text_status === "AVAILABLE") !== !!citation.text) return null;
  return { image, total };
}

export function pageLabel(citation: JournalCitation) {
  const page = metadata(citation);
  return page ? ` · PDF ${page.image.page_number}쪽` : "";
}

function PageViewer({ path, image, title }: { path: string; image: ImageInfo; title: string }) {
  const dialog = useRef<HTMLDialogElement>(null), opener = useRef<HTMLButtonElement>(null);
  const request = useRef<AbortController | null>(null);
  const url = useRef<string | null>(null);
  const heading = useId();
  const [src, setSrc] = useState(""), [error, setError] = useState(false);
  const [zoom, setZoom] = useState(1);
  const label = `PDF ${image.page_number}쪽`;
  function release() {
    request.current?.abort();
    request.current = null;
    if (url.current) URL.revokeObjectURL(url.current);
    url.current = null;
  }
  useEffect(() => release, []);
  async function open() {
    release();
    setZoom(1); setSrc(""); setError(false);
    const controller = new AbortController();
    request.current = controller;
    dialog.current?.showModal();
    try {
      const bytes = await fetchPagePng(path, controller.signal);
      if (bytes.byteLength !== image.image_bytes) throw new Error();
      const digest = await crypto.subtle.digest("SHA-256", new Uint8Array(bytes));
      if (controller.signal.aborted) return;
      const hex = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
      if (hex !== image.image_sha256) throw new Error();
      url.current = URL.createObjectURL(new Blob([bytes], { type: "image/png" }));
      setSrc(url.current);
    } catch {
      if (!controller.signal.aborted) setError(true);
    }
  }
  return <>
    <button type="button" ref={opener} onClick={() => void open()} aria-haspopup="dialog">{label} 열기</button>
    <dialog className="journal-page-viewer" ref={dialog} aria-labelledby={heading}
      onClose={() => { release(); setSrc(""); opener.current?.focus(); }}>
      <div className="journal-page-bar">
        <strong id={heading}>{label} · 검토 당시 보존된 페이지 이미지</strong>
        <button type="button" onClick={() => dialog.current?.close()}>페이지 닫기</button>
      </div>
      <div className="journal-page-bar">
        <button type="button" disabled={!src || zoom <= 1} onClick={() => setZoom(z => Math.max(1, z - 0.5))}>축소</button>
        <button type="button" disabled={!src} onClick={() => setZoom(1)}>화면 맞춤</button>
        <button type="button" disabled={!src || zoom >= 4} onClick={() => setZoom(z => Math.min(4, z + 0.5))}>확대</button>
        <span aria-live="polite">{zoom * 100}%</span>
      </div>
      {error ? <p role="alert">검증한 페이지 이미지를 열 수 없습니다. 인용과 처리 기록을 확인하세요.</p>
        : src ? <div className="journal-page-scroll" tabIndex={0} role="region" aria-label={label}>
          <img src={src} alt={`${title} · ${label}`} onError={() => setError(true)}
            style={{ height: `${zoom * 100}%`, maxWidth: `${zoom * 100}%` }}/>
        </div> : <p role="status">페이지 이미지 확인 중</p>}
    </dialog>
  </>;
}

export function CitationEvidence({ citation, candidatePath, review }: {
  citation: JournalCitation; candidatePath: string; review?: boolean;
}) {
  const [copy, setCopy] = useState("");
  const text = review ? <EvidenceText text={citation.text}/> : <blockquote className="journal-preserved-text">{citation.text}</blockquote>;
  if (citation.kind !== "review_input_image") return text;
  const page = metadata(citation);
  if (!page) return <p role="alert">페이지 번호 또는 이미지 근거 정보를 확인할 수 없어 열 수 없습니다.</p>;
  const { image, total } = page;
  const path = `${candidatePath}/citations/${encodeURIComponent(citation.citation_id)}/image`;
  async function copyHash() {
    try { await navigator.clipboard.writeText(image.image_sha256); setCopy("복사했습니다."); }
    catch { setCopy("해시를 직접 선택해 복사하세요."); }
  }
  return <div className="journal-page-evidence">
    <strong>원본 PDF {image.page_number}쪽{total ? ` / 전체 ${total}쪽` : ""}</strong>
    <p>{status[image.text_status]}</p>
    {image.text_status === "AVAILABLE" && text}
    <p>이미지 SHA-256 <code>{image.image_sha256}</code></p>
    <PageViewer key={path + image.image_sha256} path={path} title={citation.title} image={image}/>
    <button type="button" onClick={() => void copyHash()}>이미지 해시 복사</button>
    <span role="status">{copy}</span>
    <details><summary>원본 PDF 파일 정보</summary><p>PDF SHA-256 <code>{citation.original_pdf_sha256}</code></p></details>
  </div>;
}
