import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { fetchJson } from "../../lib/api";
import { WorkspaceContinuityProvider, analysisKey, useWorkspaceValue } from "../WorkspaceContinuity";
import { DashboardContinuity } from "../components/DashboardContinuity";
import { SavedAnalysisPanel } from "../components/SavedAnalysisPanel";
import { SavedAnalysisDraftProvider } from "../SavedAnalysisDrafts";

vi.mock("../../lib/api", async original => ({ ...await original<typeof import("../../lib/api")>(), fetchJson: vi.fn() }));
const record = { analysis_id: "analysis_exact", topic_id: "a", saved_at: "2026-10-11T00:00:00Z", bundle: { plan: { contract: { model: "fixture" } }, response_sha256: "raw", request_body_sha256: "body" }, receipt: { receipt_id: "r", topic_id: "a", run_id: "r", paper_id: "paper", input_origin: "MANUAL_IMPORT_UNVERIFIED", status: "needs_review", packet: { input_scope: {}, evidence_spans: [] }, draft: { summary: "saved sentence" }, validation: {} }, latest_decision: null, decisions: [] };
beforeEach(() => { vi.resetAllMocks(); vi.mocked(fetchJson).mockImplementation(async url => {
  if (url.includes("period-reviews")) return { items: [{ review_id: "period_exact", start_month: "2026-01", end_month: "2026-02", created_at: "2026-11-29T00:00:00Z" }], total: 1 } as never;
  if (url.endsWith("analysis_exact")) return record as never;
  return { items: [{ analysis_id: record.analysis_id, paper_id: "paper", model: "fixture", saved_at: record.saved_at, latest_decision: null }], page: 1, limit: 10, total: 1 } as never;
}); });

it("retains exact analysis, comparison reference and draft across Dashboard round trips", async () => {
  function ReadReference() { const [ref] = useWorkspaceValue<{ analysis_id: string } | null>(analysisKey("a", "reference"), null); return <output aria-label="reference">{ref?.analysis_id}</output>; }
  function Session({ dashboard = false, identity = "one" }) { return <MemoryRouter><WorkspaceContinuityProvider key={identity}><SavedAnalysisDraftProvider>{dashboard ? <DashboardContinuity topicId="a" papersSearch="query=spatial&page=2"/> : <SavedAnalysisPanel topicId="a"/>}<ReadReference/></SavedAnalysisDraftProvider></WorkspaceContinuityProvider></MemoryRouter>; }
  const view = render(<Session/>); fireEvent.click(screen.getByText("저장된 분석 결과")); fireEvent.click(await screen.findByRole("button", { name: "분석 열기 · paper" }));
  fireEvent.change(await screen.findByLabelText("분석 검토 메모"), { target: { value: "unfinished e\u0301 note" } });
  fireEvent.click(screen.getByRole("button", { name: /비교 기준 선택/ }));
  view.rerender(<Session dashboard/>);
  expect(screen.getByRole("link", { name: "선택한 분석 이어서 검토" }).getAttribute("href")).toBe("/topics/a/papers?query=spatial&page=2&analysis=analysis_exact");
  expect((await screen.findByRole("link", { name: /2026-01 포함/ })).getAttribute("href")).toBe("/topics/a/reports?period=period_exact");
  view.rerender(<Session/>); expect(await screen.findByLabelText("분석 검토 메모")).toHaveProperty("value", "unfinished e\u0301 note");
  expect(screen.getByLabelText("reference").textContent).toBe("analysis_exact");
  expect(vi.mocked(fetchJson).mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  view.rerender(<Session dashboard identity="two"/>); expect(screen.queryByRole("link", { name: "선택한 분석 이어서 검토" })).toBeNull();
});

it("distinguishes a failed recent-record read from an empty history", async () => {
  vi.mocked(fetchJson).mockRejectedValue(new Error("offline")); render(<MemoryRouter><DashboardContinuity topicId="a" papersSearch=""/></MemoryRouter>);
  await waitFor(() => expect(screen.getByText(/비어 있는 것으로 판정하지 않았습니다/)).toBeTruthy());
  expect(screen.queryByText("보존한 기간 리뷰가 없습니다.")).toBeNull();
});


it("uses the current navigation callback after an import response arrives late", async () => {
  let finish!: (value: never) => void;
  const previous = vi.fn(), current = vi.fn();
  vi.mocked(fetchJson).mockImplementation(async (url, options) => {
    if (options?.method === "POST") return new Promise<never>(resolve => { finish = resolve; });
    if (url.endsWith("analysis_exact")) return record as never;
    return { items: [], total: 0, page: 1, limit: 10 } as never;
  });
  const view = render(<SavedAnalysisPanel topicId="a" onSelect={previous}/>);
  fireEvent.click(screen.getByText("저장된 분석 결과"));
  const file = new File(["{}"], "fixture.json", { type: "application/json" });
  fireEvent.change(await screen.findByLabelText("분석 응답 묶음 파일"), { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: "구조화 응답 저장" }));
  await waitFor(() => expect(finish).toBeDefined());
  view.rerender(<SavedAnalysisPanel topicId="a" onSelect={current}/>);
  await act(async () => finish(record as never));
  expect(current).toHaveBeenCalledWith("analysis_exact"); expect(previous).not.toHaveBeenCalled();
});
