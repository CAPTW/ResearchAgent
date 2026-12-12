import { createHash, webcrypto } from "node:crypto";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchPagePng } from "../../lib/api";
import type { JournalCitation } from "../../lib/localSynthesis";
import { CitationEvidence, pageLabel } from "../components/CitationEvidence";

vi.mock("../../lib/api", () => ({ fetchPagePng: vi.fn() }));
const raw = Uint8Array.of(1, 2, 3).buffer;
const hash = createHash("sha256").update(new Uint8Array(raw)).digest("hex");
const citation: JournalCitation = {
  citation_id: "id/5", title: "보존 논문", kind: "review_input_image", text: "", locator: null,
  original_pdf_sha256: "a".repeat(64),
  image: { page_number: 5, width: 123, height: 456, image_bytes: 3, mime_type: "image/png", image_sha256: hash, text_status: "INVALID_CHARACTERS" },
};
const root = "/api/topics/one/local-synthesis/job/journal-candidates/c1";
const create = vi.fn(() => "blob:verified"), revoke = vi.fn();
const view = (ref = citation, path = root) => <CitationEvidence citation={ref} candidatePath={path}/>;
function open() {
  const dialog = document.querySelector("dialog")!;
  dialog.showModal = () => dialog.setAttribute("open", "");
  dialog.close = () => { dialog.removeAttribute("open"); dialog.dispatchEvent(new Event("close")); };
  fireEvent.click(screen.getByText("PDF 5쪽 열기"));
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  });
});
afterEach(() => { vi.unstubAllGlobals(); });

it("keeps legacy text-only citations readable without an image action", () => {
  render(view({ ...citation, kind: "review_input_excerpt", text: "원문" }));
  expect(screen.getByText("원문")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
});

it("shows valid text and the original page together in the reviewer", () => {
  const mixed: JournalCitation = { ...citation, text: "검토할 본문", image: { ...citation.image!, text_status: "AVAILABLE" } };
  render(<CitationEvidence citation={mixed} candidatePath={root} review/>);
  expect(screen.getByText("검토할 본문")).toBeTruthy();
  expect(screen.getByText(hash)).toBeTruthy();
  expect(pageLabel(mixed)).toBe(" · PDF 5쪽");
  expect(fetchPagePng).not.toHaveBeenCalled();
});

it("rejects malformed page metadata without an image action", () => {
  render(view({ ...citation, image: { ...citation.image!, image_sha256: "short" } }));
  expect(screen.getByRole("alert")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
});

it("requests only the cited image on demand and releases the URL on close", async () => {
  vi.mocked(fetchPagePng).mockResolvedValue(raw);
  render(view());
  expect(fetchPagePng).not.toHaveBeenCalled();
  expect(screen.getByText(/텍스트 추출 오류/)).toBeTruthy();
  open();
  const image = await screen.findByRole("img");
  expect(fetchPagePng).toHaveBeenCalledExactlyOnceWith(root + "/citations/id%2F5/image", expect.any(AbortSignal));
  expect(image.getAttribute("src")).toBe("blob:verified");
  fireEvent.click(screen.getByText("확대"));
  expect(image.style.height).toBe("150%");
  fireEvent.click(screen.getByText("화면 맞춤"));
  expect(image.style.height).toBe("100%");
  fireEvent.click(screen.getByText("페이지 닫기"));
  expect(revoke).toHaveBeenCalledWith("blob:verified");
  expect(document.activeElement).toBe(screen.getByText("PDF 5쪽 열기"));
});

it.each([{ bytes: [1] }, { bytes: [1, 2, 4] }])("never displays mismatched image bytes ($bytes)", async ({ bytes }) => {
  vi.mocked(fetchPagePng).mockResolvedValue(Uint8Array.from(bytes).buffer);
  render(view());
  open();
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(create).not.toHaveBeenCalled();
});

it("ignores late responses after switching candidates", async () => {
  let ready!: (value: ArrayBuffer) => void;
  vi.mocked(fetchPagePng).mockReturnValue(new Promise(resolve => { ready = resolve; }));
  const { rerender } = render(view());
  open();
  rerender(view(citation, root + "-other"));
  expect(vi.mocked(fetchPagePng).mock.calls[0][1].aborted).toBe(true);
  await act(async () => { ready(raw); });
  expect(create).not.toHaveBeenCalled();
});
