import { createElement, useEffect, useState, type ReactNode } from "react";
import { V2Error, V2Loading } from "./V2Primitives";

// Declare once at module scope. Cache code, never screen props or user state.
export function deferView<Props extends object>(load: () => Promise<(props: Props) => ReactNode>, label: string) {
  type View = (props: Props) => ReactNode;
  type State = { phase: "loading" } | { phase: "ready"; view: View } | { phase: "failed" };
  let resolved: View | undefined;
  let pending: Promise<View> | undefined;
  const request = () => pending ??= Promise.resolve().then(load).then(view => { resolved = view; return view; });
  function DeferredView(props: Props) {
    const [state, setState] = useState<State>(() => resolved ? { phase: "ready", view: resolved } : { phase: "loading" });
    useEffect(() => {
      if (state.phase !== "loading") return;
      let current = true;
      void request().then(view => { if (current) setState({ phase: "ready", view }); }, () => { if (current) setState({ phase: "failed" }); });
      return () => { current = false; };
    }, [state.phase]);
    if (state.phase === "failed") return <V2Error title={`${label} 화면을 불러오지 못했습니다.`}
      message="다른 화면은 계속 이용할 수 있습니다. 연결을 확인한 뒤 다시 시도하세요."
      onRetry={() => { pending = undefined; setState({ phase: "loading" }); }} />;
    // Explicit loading state avoids delaying an already available local screen
    // behind React's Suspense fallback reveal throttle.
    return state.phase === "ready" ? createElement(state.view, props) : <V2Loading label={`${label} 화면을 불러오는 중입니다.`} />;
  }
  return Object.assign(DeferredView, { preload: () => { void request().catch(() => {}); } });
}
