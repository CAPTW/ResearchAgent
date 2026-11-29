import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import cases from "../../../../tests/fixtures/common_analysis.json";
import { commonAnalysis, commonField } from "../commonAnalysis";
import { PaperBriefValue } from "../components/PaperBrief";

it.each(cases)("shared field semantics: $name", value => {
  const before = JSON.stringify(value.input);
  const field = commonField(value.input);
  expect(field.state).toBe(value.state); expect(field.value).toEqual(value.value);
  expect(JSON.stringify(value.input)).toBe(before);
  if (field.scope !== null) {
    expect(field.scope).toBe((value.input as { scope: string }).scope);
    expect(field.origin).toBe((value.input as { origin: string }).origin);
  }
});

it("renders scoped judgments separately from missing and partial extraction", () => {
  render(<><PaperBriefValue value={cases[11].input}/><PaperBriefValue value={cases[12].input}/><PaperBriefValue value={cases[13].input}/><PaperBriefValue value={null}/></>);
  expect(screen.getByText("기록된 범위에서 찾지 못함")).toBeTruthy();
  expect(screen.getByText("해당 없음으로 기록됨")).toBeTruthy();
  expect(screen.getByText("추출 불완전")).toBeTruthy();
  expect(screen.getByText("first page only")).toBeTruthy();
  expect(screen.getByText("기록 없음")).toBeTruthy();
  expect(screen.getByText(/사람의 판단 기록 · 판단 범위: theoretical proof/)).toBeTruthy();
});

it("supports nonexperimental papers without generating missing conditions", () => {
  for (const paper_type of ["theory", "review", "qualitative", "system", "experimental"]) {
    const result = commonAnalysis({ paper_type, method_summary: "e\u0301" });
    expect(result.fields.find(f => f.key === "conditions")?.state).toBe("UNRECORDED");
    expect(result.fields.find(f => f.key === "paper_type")?.value).toBe(paper_type);
    expect(result.fields.find(f => f.key === "method_summary")?.value).toBe("e\u0301");
  }
});
