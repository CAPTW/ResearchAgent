import { useState } from "react";
import { deferView } from "../deferView";

const Workspace = deferView(async () => (await import("./BrowserImportWorkspace")).BrowserImportWorkspace, "논문 일괄 반입");
export function BrowserImport(props: { topicId: string; onSaved?: () => Promise<void> }) {
  const [opened, setOpened] = useState(false);
  return <details onToggle={event => { if (event.currentTarget.open) setOpened(true); }}>
    <summary>브라우저에서 받은 논문 반입</summary>
    {opened ? <Workspace key={props.topicId} {...props}/> : null}
  </details>;
}
