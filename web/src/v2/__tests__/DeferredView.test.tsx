import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { deferView } from "../deferView";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
function Editor({ title }: { title: string }) {
  const [note, setNote] = useState("");
  return <label>{title}<input aria-label="작업 메모" value={note} onChange={event => setNote(event.target.value)} /></label>;
}

describe("deferred screen loading", () => {
  it("loads only on demand and preserves the loaded editor across prop changes", async () => {
    const pending = deferred<typeof Editor>(), load = vi.fn(() => pending.promise);
    const View = deferView(load, "검토");
    expect(load).not.toHaveBeenCalled();
    const view = render(<View title="첫 기록" />);
    expect(screen.getByText("검토 화면을 불러오는 중입니다.")).toBeTruthy();
    await act(async () => { pending.resolve(Editor); });
    fireEvent.change(screen.getByLabelText("작업 메모"), { target: { value: "미저장 메모" } });
    view.rerender(<View title="같은 세션" />);
    expect(screen.getByLabelText("작업 메모")).toHaveProperty("value", "미저장 메모");
    expect(screen.getByText("같은 세션")).toBeTruthy();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("reuses a requested preload and renders resolved code without a loading frame", async () => {
    const pending = deferred<typeof Editor>(), load = vi.fn(() => pending.promise);
    const View = deferView(load, "검토");
    View.preload(); View.preload();
    await act(async () => { pending.resolve(Editor); });
    render(<View title="준비됨" />);
    expect(screen.getByLabelText("작업 메모")).toBeTruthy();
    expect(screen.queryByText("검토 화면을 불러오는 중입니다.")).toBeNull();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("ignores a late completion after leaving the screen", async () => {
    const pending = deferred<typeof Editor>(), body = vi.fn(Editor);
    const View = deferView(() => pending.promise, "검토");
    const view = render(<View title="떠난 화면" />);
    view.unmount();
    await act(async () => { pending.resolve(body); });
    expect(body).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("작업 메모")).toBeNull();
  });

  it("keeps other input and retries only after an explicit request without leaking loader errors", async () => {
    const load = vi.fn<() => Promise<typeof Editor>>()
      .mockRejectedValueOnce(new Error("synthetic private loader diagnostic"))
      .mockResolvedValue(Editor);
    const View = deferView(load, "검토");
    render(<><Editor title="남아 있는 화면" /><View title="다시 열린 화면" /></>);
    fireEvent.change(screen.getByLabelText("작업 메모"), { target: { value: "유지할 메모" } });
    await screen.findByRole("alert");
    expect(screen.queryByText(/synthetic private/)).toBeNull();
    expect(load).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("작업 메모")).toHaveProperty("value", "유지할 메모");
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    await screen.findByText("다시 열린 화면");
    expect(screen.getAllByLabelText("작업 메모")[0]).toHaveProperty("value", "유지할 메모");
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("does not automatically retry a rejected preload on mount or remount", async () => {
    const load = vi.fn<() => Promise<typeof Editor>>().mockRejectedValue(new Error("offline"));
    const View = deferView(load, "검토");
    await act(async () => { View.preload(); });
    const first = render(<View title="첫 시도" />);
    await screen.findByRole("alert"); first.unmount();
    render(<View title="다시 방문" />);
    await screen.findByRole("alert");
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("handles a synchronous loader failure at the same local boundary", async () => {
    const View = deferView<{ title: string }>(() => { throw new Error("synthetic loader failure"); }, "검토");
    render(<View title="기록" />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText(/synthetic loader failure/)).toBeNull();
  });
});
