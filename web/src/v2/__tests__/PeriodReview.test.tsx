import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ApiError, fetchJson } from "../../lib/api";
import { PeriodReviewPanel } from "../components/PeriodReviewPanel";
import { WorkspaceContinuityProvider } from "../WorkspaceContinuity";
import type { PeriodPreview, PeriodQuery } from "../periodReviews";

vi.mock("../../lib/api", async original => ({ ...await original<typeof import("../../lib/api")>(), fetchJson: vi.fn() }));
const query: PeriodQuery = { start_month: "2026-01", end_month: "2026-03", query: "", providers: [], analysis_ids: [], from_snapshot_id: null, to_snapshot_id: null, reference_id: null };
const preview: PeriodPreview = { inputs: { topic_id: "a", query, scope: { search_scope_state: "UNKNOWN", search_runs: [], classification_version: "NOT_USED", formula_version: "V1", date_basis: "PUBLISHED_ONLY" }, analyses: [] }, input_digest: "a".repeat(64), observed_at: "2026-11-29T10:00:00Z", can_preserve: true, markdown: "# exact e\u0301",
  summary: { scope_papers: 4, scope_versions: 5, period_papers: 2, unknown_date_papers: 1, invalid_date_versions: 1, outside_period_papers: 1, filtered_out_papers: 3, selected_analyses: 0, unlinked_analyses: 0, unreviewed_analyses: 0, publication_months: [{ month: "2026-01", papers: 2 }], library_change: { state: "NOT_SELECTED" }, comparability: { state: "NO_REFERENCE", reasons: [] }, analysis_coverage: { state: "UNAVAILABLE", numerator: null, denominator: 2 } } };
const empty = { items: [], total: 0, page: 1, limit: 10, pageSize: 25 };
let posts: unknown[];
function respond(url: string, options?: RequestInit): unknown {
  if (options?.method === "POST") { const command = JSON.parse(options.body as string); posts.push(command); return { ...preview, command, review_id: "period_one", topic_id: "a", created_at: "2026-11-29T10:00:00Z", acceptance: "PRESERVED_NOT_ADOPTED" }; }
  if (url.includes("/preview?")) { const p = new URL(url, "http://local").searchParams; return { ...preview, inputs: { ...preview.inputs, query: { ...query, start_month: p.get("start_month"), end_month: p.get("end_month"), query: p.get("query") } } }; }
  if (url.endsWith("/period_one")) return { ...preview, command: { request_id: "req", query }, topic_id: "a", review_id: "period_one", created_at: "2026-11-29T10:00:00Z", acceptance: "PRESERVED_NOT_ADOPTED" };
  return empty;
}
beforeEach(() => { posts = []; vi.resetAllMocks(); vi.mocked(fetchJson).mockImplementation(async (url, options) => respond(url, options) as never); });
async function inspect() { fireEvent.change(screen.getByLabelText("시작 월 (포함)"), { target: { value: "2026-01" } }); fireEvent.change(screen.getByLabelText("종료 월 (제외)"), { target: { value: "2026-03" } }); fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 미리보기" })); return screen.findByLabelText("기간 리뷰 미리보기 결과"); }

it("reads scope and unknowns without writes, and preserves only on an explicit button", async () => {
  render(<PeriodReviewPanel topicId="a"/>); const result = await inspect();
  expect(within(result).getByText("4편")).toBeTruthy(); expect(within(result).getByText(/논문 연결이 확인되지 않아/)).toBeTruthy();
  expect(within(result).getByText(/현재 주제 설정으로 대체하지 않음/)).toBeTruthy(); expect(posts).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 목록 새로고침" })); expect(posts).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 보존" })); await screen.findByLabelText("보존한 기간 리뷰 상세");
  expect(posts).toHaveLength(1); expect(screen.getByRole("link", { name: "기간 리뷰 JSON 내보내기" }).getAttribute("href")).toContain("/period_one/export?format=json");
});

it("keeps a lost-response command identical across retry and disables edits while unresolved", async () => {
  let count = 0;
  vi.mocked(fetchJson).mockImplementation(async (url, options) => { if (options?.method === "POST" && ++count === 1) { posts.push(JSON.parse(options.body as string)); throw new Error("lost response"); } return respond(url, options) as never; });
  render(<PeriodReviewPanel topicId="a"/>); await inspect(); fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 보존" }));
  await screen.findByText(/저장 결과를 확인하지 못했습니다/); expect(screen.getByLabelText("기간 리뷰 검색").closest("fieldset")?.disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "같은 기간 리뷰 보존 재시도" })); await screen.findByLabelText("보존한 기간 리뷰 상세");
  expect(posts).toHaveLength(2); expect(posts[0]).toEqual(posts[1]);
});

it("ignores a late preview after a period edit and marks old results as stale", async () => {
  render(<PeriodReviewPanel topicId="a"/>); await inspect();
  let resolve!: (value: never) => void;
  vi.mocked(fetchJson).mockImplementation(url => url.includes("/preview?") ? new Promise(done => { resolve = done; }) : Promise.resolve(empty as never));
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 미리보기" }));
  fireEvent.change(screen.getByLabelText("종료 월 (제외)"), { target: { value: "2026-04" } });
  await act(async () => resolve({ ...preview, summary: { ...preview.summary, scope_papers: 999 } } as never));
  expect(screen.queryByText("999편")).toBeNull(); expect(screen.getByText(/범위가 바뀌었습니다/)).toBeTruthy(); expect(screen.getByRole("button", { name: "기간 리뷰 보존" })).toHaveProperty("disabled", true);
});

it("does not substitute records after a detail error or expose a late response to another topic", async () => {
  let resolve!: (value: never) => void;
  vi.mocked(fetchJson).mockImplementation(url => url.endsWith("/period_one") ? new Promise(done => { resolve = done; }) : Promise.resolve(empty as never));
  const view = render(<PeriodReviewPanel key="a" topicId="a" initialId="period_one"/>);
  await waitFor(() => expect(resolve).toBeDefined()); view.rerender(<PeriodReviewPanel key="b" topicId="b" initialId="missing"/>);
  await act(async () => resolve(respond("/period_one") as never));
  expect(screen.queryByLabelText("보존한 기간 리뷰 상세")).toBeNull(); expect(await screen.findByText(/다른 기록으로 대체하지 않았습니다/)).toBeTruthy();
});

it("keeps old preview labeled on partial failure and rejects changed-source preservation", async () => {
  render(<PeriodReviewPanel topicId="a"/>); await inspect();
  vi.mocked(fetchJson).mockImplementation(async (url, options) => { if (options?.method === "POST") throw new ApiError("changed", 409, "period_review_source_changed"); if (url.includes("/memory/")) throw new Error("partial"); return respond(url, options) as never; });
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 목록 새로고침" })); await screen.findByText(/스냅샷 목록을 확인하지 못했습니다/);
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 보존" })); await screen.findByText(/보존이 거부되었습니다/);
  expect(screen.queryByLabelText("기간 리뷰 미리보기 결과")).toBeNull(); expect(posts).toEqual([]);
});

it("restores period form in-session and clears it at a new authentication boundary", async () => {
  function Session({ shown = true, identity = "one" }) { return <WorkspaceContinuityProvider key={identity}>{shown ? <PeriodReviewPanel topicId="a"/> : <p>dashboard</p>}</WorkspaceContinuityProvider>; }
  const view = render(<Session/>); fireEvent.change(screen.getByLabelText("기간 리뷰 검색"), { target: { value: "preserved filter" } });
  view.rerender(<Session shown={false}/>); view.rerender(<Session/>); expect(screen.getByLabelText("기간 리뷰 검색")).toHaveProperty("value", "preserved filter");
  view.rerender(<Session identity="two"/>); expect(screen.getByLabelText("기간 리뷰 검색")).toHaveProperty("value", "");
});


it("uses the current navigation callback after an explicit preserve response arrives late", async () => {
  let finish!: (value: never) => void;
  let command: unknown;
  const previous = vi.fn(), current = vi.fn();
  vi.mocked(fetchJson).mockImplementation(async (url, options) => {
    if (options?.method === "POST") { command = JSON.parse(options.body as string); return new Promise<never>(resolve => { finish = resolve; }); }
    return respond(url, options) as never;
  });
  const view = render(<PeriodReviewPanel topicId="a" onSelect={previous}/>); await inspect();
  fireEvent.click(screen.getByRole("button", { name: "기간 리뷰 보존" }));
  await waitFor(() => expect(finish).toBeDefined());
  view.rerender(<PeriodReviewPanel topicId="a" onSelect={current}/>);
  await act(async () => finish({ ...preview, command, review_id: "period_one", topic_id: "a", created_at: "2026-11-29T10:00:00Z" } as never));
  expect(current).toHaveBeenCalledWith("period_one"); expect(previous).not.toHaveBeenCalled();
});
