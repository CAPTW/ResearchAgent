import { fetchJson } from "../lib/api";
import type { SavedAnalysis } from "./savedAnalyses";

export type PeriodQuery = { start_month: string; end_month: string; query: string; providers: string[]; analysis_ids: string[]; from_snapshot_id: string | null; to_snapshot_id: string | null; reference_id: string | null };
export type PeriodSummary = { scope_papers: number; scope_versions: number; period_papers: number; unknown_date_papers: number; invalid_date_versions: number; outside_period_papers: number; filtered_out_papers: number; selected_analyses: number; unlinked_analyses: number; unreviewed_analyses: number; publication_months: { month: string; papers: number }[];
  library_change: { state: string; observed_from?: string; observed_to?: string; added?: number; removed?: number };
  comparability: { state: string; reasons: string[] }; analysis_coverage: { state: string; numerator: number | null; denominator: number } };
export type PeriodInputs = { topic_id: string; query: PeriodQuery; scope: { search_scope_state: string; search_runs: unknown[]; classification_version: string; formula_version: string; date_basis: string };
  analyses: { analysis_id: string; receipt: SavedAnalysis["receipt"]; decision: SavedAnalysis["latest_decision"]; link: { state: string }; input_origin: string }[] };
export type PeriodPreview = { inputs: PeriodInputs; input_digest: string; summary: PeriodSummary; can_preserve: boolean; observed_at: string; markdown: string };
export type PeriodCommand = { request_id: string; expected_input_digest: string; query: PeriodQuery };
export type PeriodRecord = Omit<PeriodPreview, "can_preserve" | "observed_at"> & { review_id: string; topic_id: string; created_at: string; command: PeriodCommand; acceptance: string };
export type PeriodList = { items: { review_id: string; created_at: string; start_month: string; end_month: string; summary: PeriodSummary }[]; total: number; page: number; limit: number };
export const periodRoot = (topic: string) => `/api/topics/${encodeURIComponent(topic)}/period-reviews`;
export const listPeriods = (topic: string, page = 1) => fetchJson<PeriodList>(`${periodRoot(topic)}?page=${page}`);
export const getPeriod = (topic: string, id: string) => fetchJson<PeriodRecord>(`${periodRoot(topic)}/${encodeURIComponent(id)}`);
export const preservePeriod = (topic: string, command: PeriodCommand) => fetchJson<PeriodRecord>(periodRoot(topic), { method: "POST", body: JSON.stringify(command) });
export function previewPeriod(topic: string, query: PeriodQuery) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (Array.isArray(value)) value.forEach(entry => params.append(key, entry));
    else if (value !== null) params.set(key, value);
  }
  return fetchJson<PeriodPreview>(`${periodRoot(topic)}/preview?${params}`);
}
export const periodExportUrl = (topic: string, id: string, format: "markdown" | "json") => `${periodRoot(topic)}/${encodeURIComponent(id)}/export?format=${format}`;
export function initialPeriodQuery(): PeriodQuery {
  const month = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit" }).format(new Date());
  const [year, mon] = month.split("-").map(Number);
  return { start_month: `${year}-01`, end_month: `${mon === 12 ? year + 1 : year}-${String(mon === 12 ? 1 : mon + 1).padStart(2, "0")}`, query: "", providers: [], analysis_ids: [], from_snapshot_id: null, to_snapshot_id: null, reference_id: null };
}
export const seoulTime = (stamp?: string) => stamp && Number.isFinite(Date.parse(stamp)) ? new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "medium" }).format(new Date(stamp)) + " (서울)" : "관측 시각 미확인";
