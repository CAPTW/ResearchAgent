import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { SavedAnalysisComparison } from "../components/SavedAnalysisComparison";
import { getAnalysis, type SavedAnalysis } from "../savedAnalyses";

vi.mock("../savedAnalyses", () => ({ getAnalysis: vi.fn() }));
const stamp = "2026-10-11T00:00:00Z";
function record(id: string, topic = "topic"): SavedAnalysis {
  const decision = { decision_id: `decision-${id}`, state: "reviewed" as const, note: `saved-note-${id}`,
    actor_id: "synthetic-reviewer", created_at: stamp,
    command: { request_id: `request-${id}`, expected_previous_id: null, state: "reviewed" as const, note: `saved-note-${id}` } };
  return { analysis_id: id, topic_id: topic, saved_at: stamp,
    bundle: { response_sha256: "response", request_body_sha256: "request", captured_at: stamp, plan: { contract: { model: `model-${id}` } } },
    receipt: { receipt_id: `receipt-${id}`, topic_id: `original-${topic}`, paper_id: "same-paper", run_id: `run-${id}`,
      input_origin: id === "left" ? "FIXTURE_SYNTHETIC" : "MANUAL_IMPORT_UNVERIFIED", status: "needs_review",
      packet: { input_scope: { schema_version: "AI_REVIEW_INPUT_SCOPE_V1", source: { preserved_text_chars: 200 }, covered_stored_chars: 100 },
        evidence_spans: [{ span_id: `span-${id}`, text: `frozen-evidence-${id}`, locator: { page: 2 } }] },
      draft: { contribution_summary: `contribution-${id}`, limitations: ["retained limitation"], cited_evidence_span_ids: [`span-${id}`] }, validation: {} },
    latest_decision: decision, decisions: [decision] };
}
const props = { topicId: "topic", currentId: "right", reference: { analysis_id: "left", paper_id: "same-paper" }, onClear: vi.fn() };
function pending<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
beforeEach(() => { vi.resetAllMocks(); vi.mocked(getAnalysis).mockImplementation(async (topic, id) => record(id, topic)); });

it("reads two distinct saved versions of the same paper only on request and separates provenance, evidence and human review", async () => {
  render(<SavedAnalysisComparison {...props}/>);
  expect(getAnalysis).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "두 분석 비교" }));
  const table = await screen.findByRole("table", { name: "저장된 분석의 조건과 내용 비교" });
  expect(vi.mocked(getAnalysis).mock.calls).toEqual([["topic", "left"], ["topic", "right"]]);
  for (const id of ["left", "right"]) {
    expect(within(table).getByText(`model-${id}`)).toBeTruthy();
    expect(within(table).getByText(`contribution-${id}`)).toBeTruthy();
    expect(within(table).getByText(`frozen-evidence-${id}`)).toBeTruthy();
    expect(within(table).getByText(`saved-note-${id}`)).toBeTruthy();
  }
  expect(within(table).getByText("합성 시험 기록 · 실제 호출 아님")).toBeTruthy();
  expect(within(table).getByText("수동 반입 · 실제 호출 미확인")).toBeTruthy();
  expect(within(table).getAllByText("구조화 기록 없음")).toHaveLength(6);
  expect(screen.getByText(/미저장 검토 메모는 포함하지 않습니다/)).toBeTruthy();
});

it("disables same-record and absent-reference comparisons and exposes explicit clear", () => {
  const view = render(<SavedAnalysisComparison {...props} currentId="left"/>);
  expect(screen.getByRole("button", { name: "두 분석 비교" })).toHaveProperty("disabled", true);
  fireEvent.click(screen.getByRole("button", { name: "비교 기준 해제" }));
  expect(props.onClear).toHaveBeenCalledOnce();
  view.rerender(<SavedAnalysisComparison {...props} reference={null}/>);
  expect(screen.getByRole("button", { name: "두 분석 비교" })).toHaveProperty("disabled", true);
  expect(getAnalysis).not.toHaveBeenCalled();
});

it.each(["topic", "current", "reference"])("refuses a response with the wrong %s identity", async mismatch => {
  vi.mocked(getAnalysis).mockImplementation(async (topic, id) => ({ ...record(id, topic),
    ...(mismatch === "topic" ? { topic_id: "other" } : id === (mismatch === "current" ? "right" : "left") ? { analysis_id: "other" } : {}) }));
  render(<SavedAnalysisComparison {...props}/>);
  fireEvent.click(screen.getByRole("button", { name: "두 분석 비교" }));
  await screen.findByRole("alert"); expect(screen.queryByRole("table")).toBeNull();
});

it.each(["topic", "current", "reference", "clear", "return_to_pair"])("discards late responses after %s changes", async change => {
  const left = pending<SavedAnalysis>(), right = pending<SavedAnalysis>();
  vi.mocked(getAnalysis).mockImplementationOnce(() => left.promise).mockImplementationOnce(() => right.promise);
  const view = render(<SavedAnalysisComparison {...props}/>);
  const button = screen.getByRole("button", { name: "두 분석 비교" });
  fireEvent.click(button); fireEvent.click(button);
  expect(getAnalysis).toHaveBeenCalledTimes(2);
  const next = { ...props, ...(change === "topic" ? { topicId: "new-topic" }
    : change === "reference" ? { reference: { analysis_id: "next-left", paper_id: "same-paper" } }
    : change === "clear" ? { reference: null } : { currentId: "next-right" }) };
  view.rerender(<SavedAnalysisComparison {...next}/>);
  if (change === "return_to_pair") view.rerender(<SavedAnalysisComparison {...props}/>);
  await act(async () => { left.resolve(record("left")); right.resolve(record("right")); });
  expect(screen.queryByRole("table")).toBeNull(); expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
});

it("keeps the complete previous pair when one refresh fails and replaces it only after both reads succeed", async () => {
  render(<SavedAnalysisComparison {...props}/>);
  fireEvent.click(screen.getByRole("button", { name: "두 분석 비교" })); await screen.findByRole("table");
  vi.mocked(getAnalysis).mockResolvedValueOnce({ ...record("left"), bundle: { ...record("left").bundle, plan: { contract: { model: "new-left" } } } }).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(screen.getByRole("button", { name: "비교 갱신" }));
  await screen.findByRole("alert");
  expect(screen.getByText("model-left")).toBeTruthy(); expect(screen.getByText("model-right")).toBeTruthy();
  expect(screen.queryByText("new-left")).toBeNull();
  vi.mocked(getAnalysis).mockImplementation(async (topic, id) => ({ ...record(id, topic),
    bundle: { ...record(id, topic).bundle, plan: { contract: { model: `new-${id}` } } } }));
  fireEvent.click(screen.getByRole("button", { name: "비교 갱신" }));
  await screen.findByText("new-right"); expect(screen.getByText("new-left")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("supports keyboard reading, folding and reopening without another request", async () => {
  const user = userEvent.setup();
  render(<SavedAnalysisComparison {...props}/>);
  screen.getByRole("button", { name: "두 분석 비교" }).focus(); await user.keyboard("{Enter}");
  await screen.findByRole("table");
  const region = screen.getByRole("region", { name: /분석 비교 표/ });
  region.focus(); expect(document.activeElement).toBe(region);
  fireEvent.click(screen.getByRole("button", { name: "비교 접기" })); expect(screen.queryByRole("table")).toBeNull();
  screen.getByRole("button", { name: "이전 비교 다시 보기" }).focus(); await user.keyboard("{Enter}");
  expect(screen.getByRole("table")).toBeTruthy(); expect(getAnalysis).toHaveBeenCalledTimes(2);
});
