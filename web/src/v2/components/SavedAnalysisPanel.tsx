import { SavedAnalysisDraftBoundary } from "../SavedAnalysisDrafts";
import { analysisKey, useWorkspaceValue } from "../WorkspaceContinuity";
import { deferView } from "../deferView";
import "./SavedAnalysisPanel.css";

const History = deferView(async () => (await import("./SavedAnalysisWorkspace")).SavedAnalysisWorkspace, "저장된 분석 결과");
type PanelProps = { topicId: string; onSelect?: (id: string) => void };
function Panel({ topicId, onSelect }: PanelProps) {
  const [open, setOpen] = useWorkspaceValue(analysisKey(topicId, "open"), false);
  return <details open={open} className="review-input-history saved-analysis-panel" onToggle={event => { setOpen(event.currentTarget.open); }}><summary>저장된 분석 결과</summary>{open ? <History topicId={topicId} onSelect={onSelect}/> : null}</details>;
}
export function SavedAnalysisPanel({ topicId, onSelect }: PanelProps) { return <SavedAnalysisDraftBoundary><Panel key={topicId} topicId={topicId} onSelect={onSelect}/></SavedAnalysisDraftBoundary>; }
