import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import type { Page } from "@playwright/test";
import { test, expect, topicA, topicB, installLedger, assertHygiene, type OwnedBackend } from "./m2-paper-bank.real-backend.helpers";

async function seed(page: Page, backend: OwnedBackend, unsupported = false) {
  const file = path.join(backend.root, unsupported ? "period-analysis-other.json" : "period-analysis.json");
  const done = spawnSync(backend.pythonExe, ["-B", "-c", "import json,sys;from pathlib import Path;from tests.test_saved_analyses import bundle;Path(sys.argv[1]).write_text(json.dumps(bundle(unsupported=sys.argv[2]=='yes')),encoding='utf-8')", file, unsupported ? "yes" : "no"], { cwd: backend.sourceRoot, env: { ...process.env, XRML_DATA_DIR: backend.dataRoot }, encoding: "utf8", windowsHide: true, timeout: 30000 });
  expect(done.status, done.stderr).toBe(0);
  const root = `/api/topics/${topicA}/saved-analyses`;
  const imported = await page.request.post(root, { data: fs.readFileSync(file), headers: { "Content-Type": "application/json" } });
  expect(imported.ok()).toBe(true); const record = await imported.json();
  const reviewed = await page.request.post(`${root}/${record.analysis_id}/decisions`, { data: { request_id: "period-human", expected_previous_id: null, state: "reviewed", note: "Human e\u0301 memo, synthetic fixture" } });
  expect(reviewed.ok()).toBe(true); return reviewed.json();
}
const output = () => process.env.XRML_REAL_BACKEND_PLAYWRIGHT_OUTPUT_DIR!;
async function range(page: Page) {
  await page.getByLabel("시작 월 (포함)", { exact: true }).fill("2025-01");
  await page.getByLabel("종료 월 (제외)", { exact: true }).fill("2027-01");
}

test("dashboard restores exact analysis filters reference focus and unfinished memo without writes", async ({ page, backend, context }, info) => {
  const referenceRecord = await seed(page, backend);
  const record = await seed(page, backend, true);
  const ledger = await installLedger(context, page);
  await page.goto(`/app/topics/${topicA}/papers?query=spatial&page=1&analysis=${referenceRecord.analysis_id}`);
  await expect(page.getByLabel("논문 제목, 저자, 키워드 검색", { exact: true })).toHaveValue("spatial");
  const note = page.getByLabel("분석 검토 메모", { exact: true });
  await expect(note).toBeVisible();
  const row = page.locator("li").filter({ has: page.getByRole("button", { name: `비교 기준 선택 · ${record.receipt.paper_id} · ${record.analysis_id}`, exact: true }) });
  await row.getByRole("button", { name: `분석 열기 · ${record.receipt.paper_id}`, exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("analysis")).toBe(record.analysis_id);
  await note.fill("Unfinished original e\u0301 note");
  const reference = page.getByRole("button", { name: `비교 기준 선택 · ${referenceRecord.receipt.paper_id} · ${referenceRecord.analysis_id}`, exact: true });
  await reference.click();
  await page.getByRole("button", { name: "두 분석 비교", exact: true }).click();
  await expect(page.getByRole("table", { name: "저장된 분석의 조건과 내용 비교" })).toBeVisible();
  await note.focus();
  const oldOffset = await note.evaluate(el => el.getBoundingClientRect().top);
  const oldTop = await page.locator(".v2-main-column").evaluate(el => el.scrollTop);
  // Navigation can scroll to the header; restore the last reader control offset.
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "대시보드", exact: true }).click();
  const resume = page.getByRole("link", { name: "선택한 분석 이어서 검토", exact: true });
  await expect(resume).toHaveAttribute("href", new RegExp(`query=spatial.*analysis=${record.analysis_id}`));
  await page.getByRole("link", { name: "기간 리뷰 범위 살펴보기", exact: true }).click();
  await range(page); await page.getByRole("button", { name: "기간 리뷰 미리보기", exact: true }).click();
  await expect(page.getByRole("region", { name: "기간 리뷰 미리보기 결과", exact: true })).toBeVisible();
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "대시보드", exact: true }).click();
  await resume.click(); await expect(note).toHaveValue("Unfinished original e\u0301 note");
  await expect(note).toBeFocused();
  await expect(page.getByRole("table", { name: "저장된 분석의 조건과 내용 비교" })).toBeVisible();
  await expect(reference).toHaveAttribute("aria-pressed", "true");
  expect(new URL(page.url()).searchParams.get("query")).toBe("spatial");
  await expect(page.getByLabel("논문 제목, 저자, 키워드 검색", { exact: true })).toHaveValue("spatial");
  const restoredTop = await page.locator(".v2-main-column").evaluate(el => el.scrollTop);
  expect(restoredTop).toBeGreaterThan(0);
  await expect.poll(async () => Math.abs((await note.evaluate(el => el.getBoundingClientRect().top)) - oldOffset)).toBeLessThan(2);
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "보고서", exact: true }).click();
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "논문 목록", exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("analysis")).toBe(record.analysis_id);
  await expect(note).toHaveValue("Unfinished original e\u0301 note");
  await backend.restart(); await page.getByRole("button", { name: "분석 이력 새로고침", exact: true }).click();
  await expect(note).toHaveValue("Unfinished original e\u0301 note");
  await note.scrollIntoViewIfNeeded(); await page.screenshot({ path: path.join(output(), "continuity-desktop.png") });
  expect(ledger.mutationRequests).toEqual([]); await assertHygiene(ledger);
  fs.writeFileSync(path.join(output(), "continuity-observations.json"), JSON.stringify({ oldTop, restoredTop, oldOffset, ledger }, null, 2));
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { exactAnalysis: true, filters: true, reference: true, focus: true, memo: true, restart: true, readWrites: 0 }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});

test("explicit period preservation retries exactly and exports frozen bytes after source changes and restart", async ({ page, backend, context }, info) => {
  const record = await seed(page, backend);
  const root = `/api/topics/${topicA}/period-reviews`;
  const ledger = await installLedger(context, page);
  await page.goto(`/app/topics/${topicA}/reports`); await range(page);
  await page.getByText("분석 선택 · 0개 / 최대 20개", { exact: true }).click();
  await page.getByRole("checkbox", { name: new RegExp(record.analysis_id) }).check();
  await page.getByRole("button", { name: "기간 리뷰 미리보기", exact: true }).click();
  const preview = page.getByRole("region", { name: "기간 리뷰 미리보기 결과", exact: true });
  await expect(preview).toContainText("Human é memo, synthetic fixture");
  expect(ledger.mutationRequests).toEqual([]);
  let attempts: string[] = [];
  await page.route(`**${root}`, async route => {
    if (route.request().method() !== "POST") return route.fallback();
    attempts.push(route.request().postData()!);
    if (attempts.length === 1) { await route.fetch(); await route.abort("failed"); } else await route.continue();
  });
  await page.getByRole("button", { name: "기간 리뷰 보존", exact: true }).click();
  await expect(page.getByText(/저장 결과를 확인하지 못했습니다/)).toBeVisible();
  await page.getByRole("button", { name: "같은 기간 리뷰 보존 재시도", exact: true }).click();
  const detail = page.getByRole("region", { name: "보존한 기간 리뷰 상세", exact: true });
  await expect(detail).toBeVisible(); expect(attempts).toHaveLength(2); expect(attempts[0]).toBe(attempts[1]);
  const id = new URL(page.url()).searchParams.get("period")!;
  const before = await (await page.request.get(`${root}/${id}/export?format=json`)).body();
  const markdown = await (await page.request.get(`${root}/${id}/export?format=markdown`)).body();
  for (const [label, expected] of [["JSON", before], ["Markdown", markdown]] as const) {
    const downloaded = page.waitForEvent("download"); await detail.getByRole("link", { name: `기간 리뷰 ${label} 내보내기`, exact: true }).click();
    const download = await downloaded; expect(fs.readFileSync((await download.path())!)).toEqual(expected);
  }
  await detail.getByRole("heading", { name: "범위와 누락", exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output(), "period-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.locator("#v2-sidebar").evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
  await detail.getByRole("heading", { name: "범위와 누락", exact: true }).scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(output(), "period-narrow.png") });
  const changed = await page.request.post(`/api/topics/${topicA}/saved-analyses/${record.analysis_id}/decisions`, { data: { request_id: "changed-after-period", expected_previous_id: record.latest_decision.decision_id, state: "rejected", note: "Changed later" } });
  expect(changed.ok()).toBe(true);
  const mutated = spawnSync(backend.pythonExe, ["-B", "-c", "import json,sys;from pathlib import Path;r=Path(sys.argv[1]);p=next((r/'runs').glob('*/triage/triage.jsonl'));a=[json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()];a[0]['published']='2099-01';p.write_text('\\n'.join(json.dumps(x,ensure_ascii=False) for x in a)+'\\n',encoding='utf-8')", backend.dataRoot], { cwd: backend.sourceRoot, encoding: "utf8", windowsHide: true, timeout: 30000 });
  expect(mutated.status, mutated.stderr).toBe(0);
  await backend.restart();
  expect(await (await page.request.get(`${root}/${id}/export?format=json`)).body()).toEqual(before);
  expect(await (await page.request.get(`${root}/${id}/export?format=markdown`)).body()).toEqual(markdown);
  expect((await (await page.request.get(root)).json()).total).toBe(1);
  await page.goto(`/app/topics/${topicA}/reports?period=${id}`); await expect(detail).toContainText("Human é memo, synthetic fixture");
  const expectedErrors = ledger.consoleErrors.splice(0); expect(expectedErrors.length).toBeGreaterThan(0); expect(expectedErrors.every(x => /ERR_FAILED/.test(x))).toBe(true); ledger.handledExpectedErrors.push(...expectedErrors);
  expect(ledger.mutationRequests).toEqual([`POST ${root}`, `POST ${root}`]); await assertHygiene(ledger);
  fs.writeFileSync(path.join(output(), "period-observations.json"), JSON.stringify({ reviewId: id, attempts, ledger }, null, 2));
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { explicitPreserve: true, identicalRetry: true, count: 1, exactDownloads: true, frozenAfterChanges: true, restartReopen: true, narrow: true }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});

test("late previews and partial failures never become another scope or topic", async ({ page, backend, context }, info) => {
  const ledger = await installLedger(context, page);
  await page.goto(`/app/topics/${topicA}/reports`); await range(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let requested!: () => void; const requestSeen = new Promise<void>(resolve => { requested = resolve; });
  await page.route(`**/period-reviews/preview?**`, async route => { const response = await route.fetch(); requested(); await held; await route.fulfill({ response }); });
  await page.getByRole("button", { name: "기간 리뷰 미리보기", exact: true }).click(); await requestSeen;
  await page.getByLabel("종료 월 (제외)", { exact: true }).fill("2028-01"); release();
  await expect(page.getByRole("region", { name: "기간 리뷰 미리보기 결과", exact: true })).toHaveCount(0);
  await page.unroute(`**/period-reviews/preview?**`);
  await page.route(`**/memory/snapshots?**`, route => route.abort("failed"));
  await page.getByRole("button", { name: "기간 리뷰 목록 새로고침", exact: true }).click();
  await expect(page.getByText(/스냅샷 목록을 확인하지 못했습니다/)).toBeVisible();
  await page.getByRole("button", { name: "기간 리뷰 미리보기", exact: true }).click();
  await expect(page.getByRole("region", { name: "기간 리뷰 미리보기 결과", exact: true })).toContainText("2028-01 제외");
  await page.unroute(`**/memory/snapshots?**`);
  await page.goto(`/app/topics/${topicB}/reports?period=missing-record`);
  await expect(page.getByText(/다른 기록으로 대체하지 않았습니다/)).toBeVisible();
  await expect(page.getByRole("region", { name: "보존한 기간 리뷰 상세", exact: true })).toHaveCount(0);
  const expectedErrors = ledger.consoleErrors.splice(0); expect(expectedErrors.every(x => /ERR_FAILED|404/.test(x))).toBe(true); ledger.handledExpectedErrors.push(...expectedErrors);
  expect(ledger.mutationRequests).toEqual([]); await assertHygiene(ledger);
  fs.writeFileSync(path.join(output(), "period-races-observations.json"), JSON.stringify({ ledger }, null, 2));
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { latePeriodIgnored: true, partialFailureVisible: true, missingRecordNotSubstituted: true, noWrites: true }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});
