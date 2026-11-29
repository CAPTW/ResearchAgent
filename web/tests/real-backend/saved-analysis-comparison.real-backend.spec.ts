import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { test, expect, topicA, installLedger, assertHygiene } from "./m2-paper-bank.real-backend.helpers";

test("two saved versions compare without changing review drafts or stored records", async ({ page, backend, context }, info) => {
  const output = process.env.XRML_REAL_BACKEND_PLAYWRIGHT_OUTPUT_DIR!;
  const files = [path.join(backend.root, "first.json"), path.join(backend.root, "second.json")];
  const seed = spawnSync(backend.pythonExe, ["-c",
    "import json,sys;from pathlib import Path;from tests.test_saved_analyses import bundle;Path(sys.argv[1]).write_text(json.dumps(bundle()),encoding='utf-8');Path(sys.argv[2]).write_text(json.dumps(bundle(unsupported=True)),encoding='utf-8')", ...files],
    { cwd: backend.sourceRoot, env: { ...process.env, XRML_DATA_DIR: backend.dataRoot, TOPIC_SCHEDULER_ENABLED: "0" }, encoding: "utf8", windowsHide: true, timeout: 30000 });
  expect(seed.status, seed.stderr).toBe(0);
  const root = `/api/topics/${topicA}/saved-analyses`;
  const records = [];
  for (const file of files) {
    const response = await page.request.post(root, { data: fs.readFileSync(file), headers: { "Content-Type": "application/json" } });
    expect(response.status()).toBe(200); records.push(await response.json());
  }
  const [left, right] = records;
  expect(left.analysis_id).not.toBe(right.analysis_id);
  expect(left.receipt.paper_id).toBe(right.receipt.paper_id);
  const reviewed = await page.request.post(`${root}/${left.analysis_id}/decisions`, { data: {
    request_id: "synthetic-comparison-review", expected_previous_id: null, state: "reviewed", note: "Saved reference review" } });
  expect(reviewed.ok()).toBe(true);
  const preserved = [await reviewed.json(), right];
  const ledger = await installLedger(context, page);
  await page.goto(`/app/topics/${topicA}/papers`);
  const disclosure = page.getByText("저장된 분석 결과", { exact: true });
  await disclosure.focus(); await disclosure.press("Enter");
  const reference = page.getByRole("button", { name: `비교 기준 선택 · ${left.receipt.paper_id} · ${left.analysis_id}`, exact: true });
  await reference.focus(); await reference.press("Enter"); await expect(reference).toHaveAttribute("aria-pressed", "true");
  const currentRow = page.locator("li").filter({ has: page.getByRole("button", { name: `비교 기준 선택 · ${right.receipt.paper_id} · ${right.analysis_id}`, exact: true }) });
  await currentRow.getByRole("button", { name: `분석 열기 · ${right.receipt.paper_id}`, exact: true }).click();
  const note = page.getByLabel("분석 검토 메모", { exact: true });
  await note.fill("Unsaved note stays in the editor");
  const comparison = page.getByRole("region", { name: "저장된 분석 비교", exact: true });
  const compare = comparison.getByRole("button", { name: "두 분석 비교", exact: true });
  await compare.focus(); await compare.press("Enter");
  const table = comparison.getByRole("table", { name: "저장된 분석의 조건과 내용 비교" });
  await expect(table).toBeVisible();
  await expect(table.getByText("Saved reference review", { exact: true })).toBeVisible();
  await expect(table.getByText("Unsaved note stays in the editor", { exact: true })).toHaveCount(0);
  await table.locator("summary").first().click();
  await expect(table.getByText(left.receipt.packet.evidence_spans[0].text, { exact: true }).first()).toBeVisible();
  await comparison.getByRole("heading", { name: "저장된 분석 비교", exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, "comparison-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.locator("#v2-sidebar").evaluate(element => element.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
  const scroll = comparison.getByRole("region", { name: /분석 비교 표/ });
  await scroll.focus(); await scroll.press("ArrowRight");
  await expect.poll(() => scroll.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(output, "comparison-narrow.png") });
  const failureRoute = `**${root}/${left.analysis_id}`;
  await page.route(failureRoute, route => route.abort("failed"));
  await comparison.getByRole("button", { name: "비교 갱신", exact: true }).click();
  await expect(comparison.getByRole("alert")).toContainText("이전 조회 사본을 유지");
  await expect(table.getByText("Saved reference review", { exact: true })).toBeVisible();
  await expect(note).toHaveValue("Unsaved note stays in the editor");
  await page.unroute(failureRoute);
  await backend.restart();
  for (const value of preserved) expect(await (await page.request.get(`${root}/${value.analysis_id}`)).json()).toEqual(value);
  await comparison.getByRole("button", { name: "비교 갱신", exact: true }).click();
  await expect(comparison.getByRole("alert")).toHaveCount(0);
  await expect(table.getByText("Saved reference review", { exact: true })).toBeVisible();
  await expect(note).toHaveValue("Unsaved note stays in the editor");
  const expectedErrors = ledger.consoleErrors.splice(0);
  expect(expectedErrors.length).toBeGreaterThan(0);
  expect(expectedErrors.every(message => /ERR_FAILED/.test(message))).toBe(true);
  ledger.handledExpectedErrors.push(...expectedErrors);
  await assertHygiene(ledger); expect(ledger.mutationRequests).toEqual([]);
  fs.writeFileSync(path.join(output, "comparison-observations.json"), JSON.stringify({ preserved, ledger }, null, 2));
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { samePaperDifferentVersions: true, draftsPreserved: true,
    failedRefreshPreservesPair: true, restartExact: true, keyboardScroll: true, noUiWrites: true }, timing: {},
    hygiene: { consoleErrors: 0, pageErrors: 0, offOriginAttempts: 0 } });
});
