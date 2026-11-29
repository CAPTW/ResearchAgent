import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { test, expect, topicA, installLedger, assertHygiene } from "./m2-paper-bank.real-backend.helpers";

test("direct screens load their own modules and defer closed paper workspaces", async ({ browser, backend }, info) => {
  test.setTimeout(90_000);
  const observations = [];
  for (const [tab, selector] of [["dashboard", ".v2-dashboard-grid"], ["papers", '.v2-paper-table'], ["insights", ".v2-insights-grid"], ["reports", ".v2-reports-grid"], ["settings", ".v2-settings-screen"]]) {
    const context = await browser.newContext({ baseURL: "http://127.0.0.1:8002", viewport: { width: 1536, height: 1024 } });
    try {
      const page = await context.newPage(), ledger = await installLedger(context, page);
      const scripts: string[] = [];
      page.on("request", request => { if (/\/assets\/.*\.js$/.test(request.url())) scripts.push(new URL(request.url()).pathname); });
      const started = Date.now();
      await page.goto(`/app/topics/${topicA}/${tab}`);
      await expect(page.locator(selector)).toBeVisible();
      const readyMs = Date.now() - started;
      if (tab === "papers" || tab === "dashboard") {
        expect(scripts.filter(file => /V2InsightsView-|ReviewPreparation-|SavedAnalysisWorkspace-|BrowserCollectionWorkspace-/.test(file))).toEqual([]);
      }
      if (tab === "papers") {
        expect(scripts.filter(file => /CartesianChart-|PieChart-|V2Kpi-/.test(file))).toEqual([]);
        await page.getByText("저장된 분석 결과", { exact: true }).click();
        await expect(page.getByText("저장된 분석이 없습니다.", { exact: true })).toBeVisible();
        expect(scripts.some(file => /SavedAnalysisWorkspace-/.test(file))).toBe(true);
      }
      expect(ledger.mutationRequests).toEqual([]);
      await assertHygiene(ledger);
      observations.push({ tab, readyMs, scripts });
    } finally { await context.close(); }
  }
  fs.writeFileSync(path.join(process.env.XRML_REAL_BACKEND_PLAYWRIGHT_OUTPUT_DIR!, "deferred-direct-screens.json"), JSON.stringify(observations, null, 2));
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { directScreens: 5, closedModulesDeferred: true, readWrites: 0 }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});

test("a delayed optional module allows navigation and restores the requested disclosure", async ({ page, context, backend }, info) => {
  const ledger = await installLedger(context, page);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await context.route(/\/assets\/SavedAnalysisWorkspace-.*\.js$/, async route => { requests += 1; await gate; await route.continue(); });
  try {
    await page.goto(`/app/topics/${topicA}/papers?query=spatial`);
    await expect(page.getByLabel("논문 제목, 저자, 키워드 검색", { exact: true })).toHaveValue("spatial");
    expect(requests).toBe(0);
    await page.getByText("저장된 분석 결과", { exact: true }).click();
    await expect(page.getByText("저장된 분석 결과 화면을 불러오는 중입니다.", { exact: true })).toBeVisible();
    expect(requests).toBe(1);
    await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "대시보드", exact: true }).click();
    await expect(page.locator(".v2-dashboard-grid")).toBeVisible();
    release();
    await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "논문 목록", exact: true }).click();
    await expect(page.getByText("저장된 분석이 없습니다.", { exact: true })).toBeVisible();
    await expect(page.getByLabel("논문 제목, 저자, 키워드 검색", { exact: true })).toHaveValue("spatial");
    expect(requests).toBe(1);
    expect(ledger.mutationRequests).toEqual([]); await assertHygiene(ledger);
    backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { oneModuleRequest: true, queryAndDisclosurePreserved: true, readWrites: 0 }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
  } finally { release(); }
});

test("a failed screen stays local and does not reload or replay an unfinished review", async ({ page, context, backend }, info) => {
  const file = path.join(backend.root, "deferred-analysis.json");
  const seed = spawnSync(backend.pythonExe, ["-B", "-c", "import json,sys;from pathlib import Path;from tests.test_saved_analyses import bundle;Path(sys.argv[1]).write_text(json.dumps(bundle()),encoding='utf-8')", file], { cwd: backend.sourceRoot, env: { ...process.env, XRML_DATA_DIR: backend.dataRoot }, encoding: "utf8", windowsHide: true, timeout: 30000 });
  expect(seed.status, seed.stderr).toBe(0);
  const response = await page.request.post(`/api/topics/${topicA}/saved-analyses`, { data: fs.readFileSync(file), headers: { "Content-Type": "application/json" } });
  expect(response.ok()).toBe(true); const record = await response.json();
  const ledger = await installLedger(context, page);
  let documents = 0, blocked = 0;
  page.on("request", request => { if (request.resourceType() === "document") documents += 1; });
  await context.route(/\/assets\/V2ReportsView-.*\.js$/, route => { blocked += 1; return route.abort("failed"); });
  await page.goto(`/app/topics/${topicA}/papers?query=spatial&analysis=${record.analysis_id}`);
  const note = page.getByLabel("분석 검토 메모", { exact: true });
  await expect(note).toBeVisible(); await note.fill("Unfinished memo survives screen load failure");
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "보고서", exact: true }).click();
  const failure = page.getByRole("alert").filter({ hasText: "보고서 화면을 불러오지 못했습니다." });
  await expect(failure).toBeVisible();
  expect(blocked).toBe(1); expect(documents).toBe(1);
  await failure.getByRole("button", { name: "다시 시도", exact: true }).click();
  // Browsers may cache a rejected module URL. A failed explicit retry must still
  // remain local; it must never force a full reload to bypass that cache.
  await expect(failure).toBeVisible();
  expect(blocked).toBeLessThanOrEqual(2); expect(documents).toBe(1);
  await page.getByRole("navigation", { name: "주제 화면" }).getByRole("link", { name: "논문 목록", exact: true }).click();
  await expect(note).toHaveValue("Unfinished memo survives screen load failure");
  expect(new URL(page.url()).searchParams.get("analysis")).toBe(record.analysis_id);
  await expect(page.getByLabel("논문 제목, 저자, 키워드 검색", { exact: true })).toHaveValue("spatial");
  expect(ledger.mutationRequests).toEqual([]); expect(documents).toBe(1);
  const expectedErrors = ledger.consoleErrors.splice(0);
  expect(expectedErrors.length).toBeGreaterThan(0);
  expect(expectedErrors.every(message => /ERR_FAILED|Failed to load resource/.test(message))).toBe(true);
  ledger.handledExpectedErrors.push(...expectedErrors); await assertHygiene(ledger);
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { localizedFailure: true, noAutomaticReload: true, exactDraftAndRecord: true, readWrites: 0 }, timing: {}, hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});
