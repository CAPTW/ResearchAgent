/** Reading only: no inferred negatives, source authority, writes or model calls. */
export const commonAnalysisFields = [
  ["research_question", "연구 질문"], ["conditions", "성립 조건"], ["paper_type", "논문 유형"],
  ["contribution_summary", "기여 요약"], ["method_summary", "방법 요약"], ["evidence_summary", "근거 요약"],
  ["limitations", "한계"], ["relevance_to_topic", "주제 관련성"], ["follow_up_questions", "후속 질문"],
  ["novelty_signal", "새로움에 대한 기록"], ["practical_implications", "활용 제안"], ["unsupported_claims", "근거가 부족한 주장"],
] as const;
export type CommonField = { state: string; origin: string; value: string | string[] | null; scope: string | null };
export const commonStateLabels: Record<string, string> = {
  UNRECORDED: "기록 없음", NOT_ASSESSED: "미평가", FORMAT_UNKNOWN: "기록 형식 미확인",
  NOT_FOUND: "기록된 범위에서 찾지 못함", NOT_APPLICABLE: "해당 없음으로 기록됨", EXTRACTION_INCOMPLETE: "추출 불완전",
};
export const commonOriginLabels: Record<string, string> = {
  MODEL_INTERPRETATION: "저장된 모델 해석", SOURCE_STATEMENT_RECORDED: "원문 명시로 기록됨", HUMAN_JUDGMENT: "사람의 판단 기록",
};
const text = (value: unknown): value is string | string[] => typeof value === "string" || Array.isArray(value) && value.every(x => typeof x === "string");
const present = (value: string | string[] | null) => typeof value === "string" ? !!value.trim() : !!value?.some(x => x.trim());
export function commonField(value: unknown): CommonField {
  const empty: CommonField = { state: "UNRECORDED", origin: "MODEL_INTERPRETATION", value: null, scope: null };
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    const v = value as Record<string, unknown>;
    if (v.schema_version !== "COMMON_ANALYSIS_FIELD_V1" || typeof v.state !== "string" || !["RECORDED", "NOT_FOUND", "NOT_APPLICABLE", "EXTRACTION_INCOMPLETE"].includes(v.state)
      || typeof v.origin !== "string" || !Object.hasOwn(commonOriginLabels, v.origin) || typeof v.scope !== "string" || !v.scope.trim()
      || v.value !== null && !text(v.value)) return { ...empty, state: "FORMAT_UNKNOWN" };
    const content = v.value as string | string[] | null;
    if (v.state === "RECORDED" && !present(content) || ["NOT_FOUND", "NOT_APPLICABLE"].includes(v.state) && present(content)) return { ...empty, state: "FORMAT_UNKNOWN" };
    return { state: v.state, origin: v.origin, value: Array.isArray(content) ? [...content] : content, scope: v.scope };
  }
  if (value === undefined || value === null) return empty;
  if (!text(value)) return { ...empty, state: "FORMAT_UNKNOWN" };
  if (value === "NOT_ASSESSED") return { ...empty, state: "NOT_ASSESSED" };
  return { ...empty, state: present(value) ? "RECORDED" : "UNRECORDED", value: Array.isArray(value) ? [...value] : value };
}
export function commonAnalysis(draft: Record<string, unknown>) {
  return { schema_version: "COMMON_ANALYSIS_VIEW_V1", fields: commonAnalysisFields.map(([key, label]) => ({ key, label, ...commonField(draft[key]) })) };
}
