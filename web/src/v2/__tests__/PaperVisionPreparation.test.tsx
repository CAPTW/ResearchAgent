import { fireEvent, render, screen, waitFor, cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PaperVisionPreparation, VisionPages } from "../components/PaperVisionPreparation";
import { readCreatedVision, readVision, type Vision, type VisionRequest } from "../../lib/reviewVision";
import * as api from "../../lib/reviewPreparation";
import * as visionApi from "../../lib/reviewVision";

const hash = "a".repeat(64);
const image = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a2ioAAAAASUVORK5CYII=";
const vision: Vision = { policy: "PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1", document_page_count: 8, renderer: "fixture", source_visual_sha256: hash,
  pages: [{ page_number: 2, mime_type: "image/png", width: 1, height: 1, image_bytes: 68, image_sha256: hash,
    image_base64: image, text: "", text_sha256: hash, text_status: "INVALID_CHARACTERS" }] };
const body: VisionRequest = { request_id: "request-1", run_id: "run", paper_id: "paper", expected_pdf_sha256: hash, first_page: 2, last_page: 2 };
const response = (request: VisionRequest) => ({ schema_version: "PAPER_REVIEW_PREPARATION_V4", preparation_id: `rprep_${hash}`,
  source: { run_id: "run", paper_id: "paper", artifact_sha256: hash }, specification: request, vision });

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
describe("original page and text input", () => {
  it("keeps a rejected extraction visibly separate from the actual page image", () => {
    render(<VisionPages value={vision}/>);
    expect(screen.getByText(/8페이지 중 2페이지/)).toBeTruthy();
    expect(screen.getByText(/이미지로 검토 · 추출 텍스트 제외/)).toBeTruthy();
    expect(screen.getByAltText("검토 입력 원본 PDF 2페이지").getAttribute("src")).toBe(`data:image/png;base64,${image}`);
    expect(screen.getByText(/INVALID_CHARACTERS/)).toBeTruthy();
    expect(readVision({ ...vision, pages: [{ ...vision.pages[0], text: "corrupt but not omitted" }] })).toBeNull();
    expect(readVision({ ...vision, pages: [{ ...vision.pages[0], mime_type: "text/html" }] })).toBeNull();
  });
  it("rejects mismatched page range and source in a successful HTTP response", () => {
    expect(readCreatedVision(response(body), body)).toBe(`rprep_${hash}`);
    expect(() => readCreatedVision(response({ ...body, last_page: 3 }), body)).toThrow();
    expect(() => readCreatedVision({ ...response(body), source: { run_id: "other" } }, body)).toThrow();
  });
  it("makes no provider call, bounds the page range, and reuses the exact pending request", async () => {
    vi.spyOn(api, "getPdfExtractions").mockResolvedValue({ pdfs: [{ run_id: "run", paper_id: "paper", pdf_sha256: hash, pdf_bytes: 100 }] });
    const create = vi.spyOn(visionApi, "createVision").mockRejectedValueOnce(new Error("response lost")).mockImplementation(async (_root, request) => response(request));
    const opened = vi.fn();
    render(<PaperVisionPreparation root="/fixture" onPrepared={opened}/>);
    fireEvent.click(screen.getByText("원본 페이지 + 텍스트로 Vision 검토 준비"));
    await screen.findByRole("option");
    fireEvent.change(screen.getByLabelText("마지막 페이지 (포함)"), { target: { value: "5" } });
    expect(screen.getByRole("button", { name: "페이지 이미지와 정상 텍스트 고정" }).hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("첫 페이지"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("마지막 페이지 (포함)"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "페이지 이미지와 정상 텍스트 고정" }));
    await screen.findByText(/response lost/);
    expect(create).toHaveBeenCalledTimes(1);
    expect(opened).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "같은 페이지 준비 요청 확인" }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith(`rprep_${hash}`));
    expect(create.mock.calls[0]).toEqual(create.mock.calls[1]);
    expect(create.mock.calls[0][1]).toMatchObject({ first_page: 2, last_page: 2, expected_pdf_sha256: hash });
  });
});
