import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../lib/api";
import { BrowserImport } from "../components/BrowserImport";
import { BrowserImportWorkspace, readBrowserImport } from "../components/BrowserImportWorkspace";

vi.mock("../../lib/api", async original => ({ ...await original<typeof api>(), fetchJson: vi.fn(), getApiBase: () => "http://127.0.0.1:8765" }));
const makeBatch = () => ({ schema_version: "BROWSER_IMPORT_V1", batch_id: "bi_" + "b".repeat(64), topic_id: "topic", preview_digest: "c".repeat(64),
  acquisition_mode: "browser_ui_observation", external_ai_state: "NOT_SENT", items: Array.from({ length: 3 }, (_, index) => ({
    observation: { item_id: `item-${index}`, title: `Fixture paper ${index}`, authors: ["Fixture Author"], source_url: `https://publisher.invalid/paper/${index}`,
      provider: "fixture", native_id: `id-${index}`, doi: null, version: null, published: "2020-05", sha256: "d".repeat(64), bytes: 150, association_issue: "none_observed" },
    pdf: { sha256: "d".repeat(64), bytes: 150, pages: 4 }, saved: null as null | { run_id: string; paper_version_id: string; canonical_paper_id: string; attachment_id: string }, error: null as null | string })) });
beforeEach(() => vi.resetAllMocks());
const writes = () => vi.mocked(api.fetchJson).mock.calls.filter(([, init]) => init?.method === "POST");
const mount = () => render(<MemoryRouter><BrowserImportWorkspace topicId="topic"/></MemoryRouter>);

it("does not fetch or load an import workspace until explicitly opened", async () => {
  render(<MemoryRouter><BrowserImport topicId="topic"/></MemoryRouter>);
  expect(api.fetchJson).not.toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "브라우저 논문 일괄 반입" })).toBeNull();
});

it("three PDFs need no file inputs and one batch confirmation", async () => {
  const batch = makeBatch();
  vi.mocked(api.fetchJson).mockImplementation(async (_path, init) => {
    if (init?.method === "POST") return { ...batch, items: batch.items.map((item, i) => ({ ...item, saved: { run_id: `run-${i}`, paper_version_id: `version-${i}`, canonical_paper_id: `paper-${i}`, attachment_id: "pdfa_" + "e".repeat(64) } })) } as never;
    return { batches: [batch] } as never;
  });
  const view = mount();
  const confirm = await screen.findByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인" });
  expect(view.container.querySelectorAll('input[type="file"]')).toHaveLength(0);
  expect(writes()).toHaveLength(0);
  fireEvent.click(confirm);
  await screen.findByText("3편을 연결했습니다. 본문 추출·AI 실행은 시작하지 않았습니다.");
  expect(writes()).toHaveLength(1);
  expect(vi.mocked(api.fetchJson).mock.calls.every(([url]) => url.startsWith("/api/topics/topic/browser-imports"))).toBe(true);
  expect(screen.getAllByRole("link", { name: "PDF 대조하기" })[0].getAttribute("href")).toBe(`http://127.0.0.1:8765/api/topics/topic/browser-imports/${batch.batch_id}/items/item-0/pdf`);
  expect(JSON.parse(writes()[0][1]!.body as string)).toEqual({ preview_digest: batch.preview_digest, item_ids: ["item-0", "item-1", "item-2"], identity_confirmed: true });
  const links = screen.getAllByRole("link", { name: "이 PDF로 본문 검토 준비" });
  expect(links).toHaveLength(3);
  expect(links[0].getAttribute("href")).toContain("paper=version-0&attachment=pdfa_");
});

it("known mismatches and missing PDFs are held while normal items remain selectable", async () => {
  const batch = makeBatch();
  batch.items[0].observation.association_issue = "mismatch";
  const missing = { ...batch.items[1], pdf: null };
  vi.mocked(api.fetchJson).mockResolvedValue({ batches: [{ ...batch, items: [batch.items[0], missing, batch.items[2]] }] } as never);
  mount();
  await screen.findByRole("button", { name: "선택한 1편의 논문·PDF 연결 확인" });
  expect(screen.getByRole("checkbox", { name: "Fixture paper 0 반입 선택" })).toHaveProperty("disabled", true);
  expect(screen.getByRole("checkbox", { name: "Fixture paper 1 반입 선택" })).toHaveProperty("disabled", true);
});

it("a lost response requires an explicit read before further writes", async () => {
  vi.mocked(api.fetchJson).mockImplementation(async (_path, init) => {
    if (init?.method === "POST") throw Error("lost");
    return { batches: [makeBatch()] } as never;
  });
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인" }));
  await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인" })).toHaveProperty("disabled", true);
  expect(writes()).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "반입 목록 새로고침" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인" })).toHaveProperty("disabled", false));
  expect(writes()).toHaveLength(1);
});

it("keeps successes visible when one item fails", async () => {
  const batch = makeBatch();
  vi.mocked(api.fetchJson).mockImplementation(async (_path, init) => {
    if (init?.method === "POST") return { ...batch, items: batch.items.map((item, i) => i === 1 ? { ...item, error: "failed" } : { ...item, saved: { run_id: `run-${i}`, paper_version_id: `version-${i}`, canonical_paper_id: `paper-${i}`, attachment_id: "pdfa_" + "e".repeat(64) } }) } as never;
    return { batches: [batch] } as never;
  });
  mount(); fireEvent.click(await screen.findByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인" }));
  await screen.findByText("2편 연결, 1편 보류. 성공한 논문은 다시 저장하지 않습니다.");
  expect(screen.getAllByRole("link", { name: "이 PDF로 본문 검토 준비" })).toHaveLength(2);
});

it.each(["foreign topic", "changed hash", "unsafe URL", "duplicate id", "extension evidence"])("rejects %s readback", kind => {
  const batch = makeBatch();
  if (kind === "foreign topic") batch.topic_id = "foreign";
  if (kind === "changed hash") batch.items[0].pdf.sha256 = "f".repeat(64);
  if (kind === "unsafe URL") batch.items[0].observation.source_url = "javascript:alert(1)";
  if (kind === "duplicate id") batch.items[1].observation.item_id = batch.items[0].observation.item_id;
  if (kind === "extension evidence") batch.acquisition_mode = "BROWSER_DOWNLOADS_API";
  expect(() => readBrowserImport(batch, "topic")).toThrow();
});
