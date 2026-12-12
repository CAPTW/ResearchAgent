import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { test, expect, topicA, topicB, installLedger, assertHygiene } from "./m2-paper-bank.real-backend.helpers";

test("browser batch PDFs reach exact extraction, synthetic review, frozen Journal and restart", async ({ page, backend, context }, info) => {
  test.setTimeout(120000);
  const ledger = await installLedger(context, page);
  const artifacts = process.env.XRML_REAL_BACKEND_PLAYWRIGHT_OUTPUT_DIR!;
  const seed = spawnSync(backend.pythonExe, ["-c", `import base64,json,fitz
from tests.test_browser_import import observation
with fitz.open() as doc:
 doc.new_page().insert_textbox((50,50,540,700), 'Synthetic AR machine learning evidence. Not real research. ' * 20)
 raw=doc.tobytes()
print(json.dumps(dict(raw=base64.b64encode(raw).decode(), request=dict(request_id='browser-journey',items=[observation(i,raw).model_dump() for i in range(3)]))))
`], { cwd: backend.sourceRoot, env: { ...process.env, XRML_DATA_DIR: backend.dataRoot }, encoding: "utf8", windowsHide: true, timeout: 15000 });
  expect(seed.status, seed.stderr).toBe(0);
  const fixture = JSON.parse(seed.stdout);
  const importRoot = `/api/topics/${topicA}/browser-imports`;
  const created = await page.request.post(importRoot, { data: fixture.request });
  expect(created.status()).toBe(200);
  const batch = await created.json();
  for (const observation of fixture.request.items) {
    const uploaded = await page.request.put(`${importRoot}/${batch.batch_id}/items/${observation.item_id}/pdf`, { data: Buffer.from(fixture.raw, "base64"), headers: { "Content-Type": "application/pdf" } });
    expect(uploaded.status()).toBe(200);
  }
  const stagedBeforeRestart = await (await page.request.get(`${importRoot}/${batch.batch_id}`)).json();
  await backend.restart();
  expect(await (await page.request.get(`${importRoot}/${batch.batch_id}`)).json()).toEqual(stagedBeforeRestart);
  await page.goto(`/app/topics/${topicA}/papers`);
  await page.getByText("브라우저에서 받은 논문 반입", { exact: true }).click();
  const imports = page.getByRole("region", { name: "브라우저 논문 일괄 반입", exact: true });
  await expect(imports.getByRole("checkbox")).toHaveCount(3);
  expect(await imports.locator('input[type="file"]').count()).toBe(0);
  const confirmed = page.waitForResponse(response => response.url().endsWith(`/browser-imports/${batch.batch_id}/confirm`) && response.request().method() === "POST");
  await imports.getByRole("button", { name: "선택한 3편의 논문·PDF 연결 확인", exact: true }).click();
  const saved = await (await confirmed).json();
  await expect(imports.getByText("3편을 연결했습니다. 본문 추출·AI 실행은 시작하지 않았습니다.", { exact: true })).toBeVisible();
  expect(saved.items.every((row: { saved: unknown; error: unknown }) => row.saved && !row.error)).toBe(true);
  const selected = saved.items[0].saved;
  await imports.getByRole("link", { name: "이 PDF로 본문 검토 준비", exact: true }).first().click();
  await page.reload();
  expect(new URL(page.url()).searchParams.get("attachment")).toBe(selected.attachment_id);
  await page.getByText("본문 구간 검토 준비", { exact: true }).click();
  await page.getByText("PDF 전체 텍스트 추출·범위 확인", { exact: true }).click();
  await expect(page.getByLabel("추출할 로컬 PDF", { exact: true })).not.toHaveValue("");
  const extracted = page.waitForResponse(response => response.url().endsWith("/pdf-extractions") && response.request().method() === "POST");
  await page.getByRole("button", { name: "선택한 PDF 전체 텍스트 추출", exact: true }).click();
  const extraction = (await (await extracted).json()).extraction;
  expect(extraction.pdf.attachment_id).toBe(selected.attachment_id);
  expect(extraction.pdf.pdf_sha256 ?? extraction.pdf.sha256).toBe(fixture.request.items[0].sha256);
  const reviewFixture = spawnSync(backend.pythonExe, ["-c", `import json,sys
from app.auth.resource_access import local_resource_actor
from app.domain.review_preparation import Prepare,encoded,sha
from app.domain.review_offline import Execute
from app.services import review_preparation,review_offline,paper_bank
from app.repositories import ai_review_drafts
topic,version,extraction=sys.argv[1:]; actor=local_resource_actor()
source=next(s for s in review_preparation.sources(topic,version,actor)['sources'] if s.get('extraction_id')==extraction)
body=Prepare(request_id='browser-journey',run_id=source['run_id'],paper_id=source['paper_id'],expected_source_digest=source['source_digest'],start=0,end=min(12000,source['source_chars']))
preparation=review_preparation.prepare(topic,version,body,actor)
result=review_offline.execute(review_offline.OfflineReviewRuntime(),topic,version,preparation['preparation_id'],Execute(request_id='browser-journey',expected_preparation_digest=sha(encoded(preparation))),actor)
history=ai_review_drafts.list_input_history(topic_id=topic,occurrences=[(source['run_id'],source['paper_id'])])
receipt=next(r for r in history if r['receipt_id']==result['receipt_id'])
item=next(i for i in paper_bank.list_topic_papers(topic,page_size=100)['items'] if i['paperVersionId']==version)
print(json.dumps(dict(item=item,receipt=receipt),ensure_ascii=False))
`, topicA, selected.paper_version_id, extraction.extraction_id], { cwd: backend.sourceRoot, env: { ...process.env, XRML_DATA_DIR: backend.dataRoot }, encoding: "utf8", windowsHide: true, timeout: 15000 });
  expect(reviewFixture.status, reviewFixture.stderr).toBe(0);
  const { item, receipt } = JSON.parse(reviewFixture.stdout);
  expect(receipt.packet.source_preparation.source).toEqual(extraction.source);
  expect(receipt.packet.source_preparation.source.artifact_ref).toBe(`run:extractions/${extraction.extraction_id}/document.txt`);
  const components = receipt.packet.input_scope.components.filter((part: { chars: number }) => part.chars > 0).map((part: { json_pointer: string }) => part.json_pointer).sort();
  await page.goto(`/app/topics/${topicA}/papers?paper=${item.paperVersionId}`);
  const drawer = page.getByRole("region", { name: "논문 상세", exact: true });
  await drawer.getByText("검토 입력·결과 이력", { exact: true }).click();
  await drawer.getByRole("button", { name: `입력·결과 열기 · ${receipt.receipt_id}`, exact: true }).click();
  const choose = drawer.getByRole("button", { name: "보고서 입력에 이 기록 선택", exact: true });
  await choose.focus(); await choose.press("Enter");
  await expect(page.getByRole("region", { name: "보고서에 선택한 검토 기록" })).toContainText(receipt.receipt_id);
  await drawer.getByRole("button", { name: "논문 상세 닫기" }).click();
  await page.getByRole("button", { name: "선택 보고서 입력 고정" }).click();
  const panel = page.getByRole("region", { name: "선택 문헌 근거 초안" });
  await expect(panel.getByText("수동 진행 가능 · 0 / 3 단계")).toBeVisible();
  const jobId = new URL(page.url()).searchParams.get("synthesis")!;
  const root = `/api/topics/${topicA}/local-synthesis/${jobId}`;
  const frozen = await (await page.request.get(root)).json();
  expect(frozen.inputs.schema_version).toBe("LOCAL_EVIDENCE_SYNTHESIS_V2");
  expect(frozen.inputs.papers[0].review_input).toEqual({ schema_version: "FROZEN_REVIEW_INPUT_V1", receipt, selected_component_ids: components });
  await panel.getByText("고정 입력 1편과 근거", { exact: true }).click();
  await panel.getByText(item.title, { exact: true }).click();
  await expect(panel.getByText(`고정한 검토 기록: ${receipt.receipt_id}`, { exact: true })).toBeVisible();
  await expect(panel.getByRole("heading", { name: "과거 검토 결과 · 원문 사실과 구분되는 해석" })).toBeVisible();
  await panel.getByText(`고정한 검토 기록: ${receipt.receipt_id}`, { exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(artifacts, "browser-import-frozen-wide.png") });
  for (let step=1; step<=3; step++) {
    await panel.getByRole("button", { name: "다음 한 단계 실행" }).click();
    await expect(panel.getByText(`${step===3?"근거 초안 준비됨":"수동 진행 가능"} · ${step} / 3 단계`)).toBeVisible();
  }
  await panel.getByText("저널 입력·결과 파일 교환", { exact: true }).click();
  const exchange = panel.getByRole("region", { name: "저널 결과 교환" });
  await exchange.getByRole("button", { name: "저널 고정 입력 확인" }).click();
  await expect(exchange.getByText(`고정한 검토 기록: ${receipt.receipt_id}`, { exact: true })).toBeVisible();
  const packet = await (await page.request.get(root + "/journal-exchange")).json();
  expect(packet.review_inputs[0]).toMatchObject({ receipt_id: receipt.receipt_id, selected_component_ids: components, review_result: receipt.draft, input_scope: receipt.packet.input_scope, source_preparation: receipt.packet.source_preparation });
  const refs = packet.references.filter((ref: { kind: string }) => ref.kind === "review_input_excerpt");
  expect(refs).toHaveLength(components.length);
  expect(refs.every((ref: { review_receipt_id: string }) => ref.review_receipt_id === receipt.receipt_id)).toBe(true);
  await panel.getByText("저장된 생성 결과", { exact: true }).click();
  const results = panel.getByRole("region", { name: "저장된 저널 생성 결과" });
  await results.getByText("새 생성 요청 준비", { exact: true }).click();
  const form = results.getByRole("form", { name: "생성 요청 준비" });
  await form.getByLabel("오프라인 합성 요청 준비").check();
  const preparedResponse = page.waitForResponse(response=>response.url().endsWith(`${root}/journal-executions`) && response.request().method()==="POST");
  await form.getByRole("button", { name: "로컬 생성 요청 준비" }).click();
  const prepared = (await (await preparedResponse).json()).execution;
  expect(prepared.contract.provider_request.prompt).toContain(receipt.receipt_id);
  const offline = results.getByRole("region", { name: "오프라인 합성 실행", exact: true });
  await offline.getByRole("button", { name: "오프라인 합성 실행 승인 기록", exact: true }).click();
  await expect(offline.getByText(/승인만 기록했습니다/)).toBeVisible();
  await offline.getByRole("button", { name: "승인한 오프라인 합성 실행", exact: true }).click();
  await expect(results.getByText(/최근 저장 상태: 응답 저장 완료 · 시도 1/)).toBeVisible();
  await results.getByRole("button", { name: "검토 후보로 보존·열기" }).click();
  const candidate = results.getByRole("article", { name: "생성 결과 저널 후보" });
  const editor = candidate.getByRole("region", { name: "저널 근거 판단 편집" });
  await editor.getByLabel("문장 1 근거 판단").selectOption("limited");
  await editor.getByLabel("문장 1 검토 메모").fill("합성 결과이며 과거 검토 입력 연결만 확인했습니다.");
  await editor.getByLabel("저널 전체 검토 메모").fill("원문 전체 검토·실제 외부 모델 실행은 미확인입니다.");
  await editor.getByRole("button", { name: "저널로 채택", exact: true }).click();
  await expect(candidate.getByText("현재 사람의 검토 상태: 저널로 채택", { exact: true })).toBeVisible();
  const review = candidate.getByRole("article", { name: "보존된 저널 검토 기록" });
  const [download] = await Promise.all([page.waitForEvent("download"), review.getByRole("button", { name: "채택 저널 검토·근거 JSON 내려받기" }).click()]);
  const output = path.join(artifacts, "browser-import-journal.json"); await download.saveAs(output);
  const bundle = JSON.parse(fs.readFileSync(output, "utf8"));
  expect(bundle.candidate.packet.review_inputs).toEqual(packet.review_inputs);
  await candidate.getByText("선택한 과거 검토 문맥 1개", { exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => { const box = await page.locator("#v2-sidebar").boundingBox(); return box ? box.x + box.width : 0; }).toBeLessThanOrEqual(0);
  await candidate.getByText(`고정한 검토 기록: ${receipt.receipt_id}`, { exact: true }).scrollIntoViewIfNeeded();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(artifacts, "browser-import-journal-narrow.png") });
  await page.goto(`/app/topics/${topicB}/reports`);
  await expect(page.getByText(`고정한 검토 기록: ${receipt.receipt_id}`, { exact: true })).toHaveCount(0);
  expect((await page.request.get(root.replace(`/topics/${topicA}/`,`/topics/${topicB}/`))).status()).toBe(404);
  await page.goto("about:blank"); await backend.restart();
  const reopened = await (await page.request.get(root)).json();
  expect(reopened.inputs).toEqual(frozen.inputs);
  expect(await (await page.request.get(root + "/journal-exchange")).json()).toEqual(packet);
  const reread = await (await page.request.get(`${root}/journal-candidates/${bundle.candidate.candidate_id}/reviews/${bundle.review.review_id}/export?format=json`)).json();
  expect(JSON.parse(reread.content)).toEqual(bundle);
  expect(await (await page.request.get(importRoot + "/" + saved.batch_id)).json()).toEqual(saved);
  expect(bundle.candidate.packet.review_inputs[0].source_preparation).toEqual(receipt.packet.source_preparation);
  await assertHygiene(ledger);
  expect(ledger.mutationRequests.filter(value => value.endsWith("/confirm"))).toHaveLength(1);
  backend.writeJourneyResult({ journey: info.title, migrationIds: [], assertions: { threePapers: true, fileChoosers: 0, identityConfirmations: 1, exactAttachment: true, syntheticOnly: true, exportRestartEqual: true, passed: info.status === "passed" }, timing: {}, hygiene: { consoleErrors: ledger.consoleErrors.length, pageErrors: ledger.pageErrors.length, offOriginAttempts: ledger.offOriginAttempts.length } });
});
