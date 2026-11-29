import { useState } from "react";
import { deferView } from "../deferView";
import type { Props } from "./BrowserCollectionWorkspace";
export type { Candidate } from "./BrowserCollectionWorkspace";
import "./BrowserCollection.css";

const Workspace = deferView(async () => (await import("./BrowserCollectionWorkspace")).BrowserCollectionWorkspace, "브라우저 논문 수집");
export function BrowserCollection(props: Props) {
  const [opened, setOpened] = useState(false);
  return <details className="browser-collection-panel" onToggle={event => { if (event.currentTarget.open) setOpened(true); }}><summary>브라우저에서 논문 수집</summary>{opened ? <Workspace key={props.topicId} {...props}/> : null}</details>;
}
