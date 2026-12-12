import { fetchJson } from "./api";
import type { LocalPdf } from "./reviewPreparation";

export type VisionPage = {
  page_number: number; mime_type: "image/png"; width: number; height: number;
  image_bytes: number; image_sha256: string; image_base64: string;
  text: string; text_sha256: string;
  text_status: "AVAILABLE" | "INVALID_CHARACTERS" | "EMPTY" | "EXTRACTION_FAILED" | "TEXT_LIMIT_EXCEEDED";
};
export type Vision = { policy: "PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1"; document_page_count: number;
  renderer: string; source_visual_sha256: string; pages: VisionPage[] };
export type VisionRequest = { request_id: string; run_id: string; paper_id: string; expected_pdf_sha256: string;
  attachment_id?: string; first_page: number; last_page: number };
const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === "object" && !Array.isArray(value);
const hash = (value: unknown) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const integer = (value: unknown, max: number): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 1 && value <= max;
export function readVision(value: unknown): Vision | null {
  if (!object(value) || value.policy !== "PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1" || !integer(value.document_page_count, 2000)
    || typeof value.renderer !== "string" || !hash(value.source_visual_sha256) || !Array.isArray(value.pages)
    || value.pages.length < 1 || value.pages.length > 4) return null;
  const pages = value.pages;
  for (const [index, page] of pages.entries()) {
    if (!object(page) || !integer(page.page_number, value.document_page_count) || index > 0 && page.page_number !== pages[index - 1].page_number + 1
      || page.mime_type !== "image/png" || !integer(page.width, 2048) || !integer(page.height, 2048) || !integer(page.image_bytes, 2000000)
      || !hash(page.image_sha256) || !hash(page.text_sha256) || typeof page.image_base64 !== "string"
      || page.image_base64.length > 2666668 || !/^[A-Za-z0-9+/]+={0,2}$/.test(page.image_base64)
      || typeof page.text !== "string" || !["AVAILABLE", "INVALID_CHARACTERS", "EMPTY", "EXTRACTION_FAILED", "TEXT_LIMIT_EXCEEDED"].includes(String(page.text_status))
      || (page.text_status === "AVAILABLE") !== (page.text.length > 0)) return null;
  }
  return value as Vision;
}
export function readVisionPdfs(value: unknown): LocalPdf[] {
  if (!object(value) || !Array.isArray(value.pdfs)) throw new Error("PDF 목록을 확인할 수 없습니다.");
  return value.pdfs.map(pdf => {
    if (!object(pdf) || typeof pdf.run_id !== "string" || typeof pdf.paper_id !== "string" || !hash(pdf.pdf_sha256)
      || !integer(pdf.pdf_bytes, 25000000) || (pdf.attachment_id !== undefined && (typeof pdf.attachment_id !== "string" || !/^pdfa_[a-f0-9]{64}$/.test(pdf.attachment_id)))) throw new Error("PDF 출처를 확인할 수 없습니다.");
    return pdf as LocalPdf;
  });
}
export const createVision = (root: string, body: VisionRequest) => fetchJson<unknown>(`${root}/vision`, { method: "POST", body: JSON.stringify(body) });
export function readCreatedVision(value: unknown, body: VisionRequest): string {
  const vision = object(value) ? readVision(value.vision) : null;
  if (!object(value) || value.schema_version !== "PAPER_REVIEW_PREPARATION_V4" || typeof value.preparation_id !== "string"
    || !/^rprep_[a-f0-9]{64}$/.test(value.preparation_id) || !object(value.source) || !object(value.specification)
    || value.source.run_id !== body.run_id || value.source.paper_id !== body.paper_id || value.source.artifact_sha256 !== body.expected_pdf_sha256
    || value.specification.request_id !== body.request_id || value.specification.first_page !== body.first_page || value.specification.last_page !== body.last_page
    || (value.specification.attachment_id ?? undefined) !== body.attachment_id || !vision
    || vision.pages[0].page_number !== body.first_page || vision.pages[vision.pages.length - 1].page_number !== body.last_page) throw new Error("저장 응답의 PDF·페이지 범위를 확인할 수 없습니다. 같은 요청으로 확인하세요.");
  return value.preparation_id;
}
