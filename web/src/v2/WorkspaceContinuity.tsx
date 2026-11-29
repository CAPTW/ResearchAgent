import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode, type SetStateAction } from "react";

function createStore() {
  const values = new Map<string, unknown>(), listeners = new Set<() => void>();
  return { get: (key: string) => values.get(key), set(key: string, value: unknown) { values.set(key, value); listeners.forEach(fn => fn()); },
    subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; } };
}
const Context = createContext<ReturnType<typeof createStore> | null>(null);
// Memory only, inside the existing authentication-revision boundary. Never localStorage.
export function WorkspaceContinuityProvider({ children }: { children: ReactNode }) {
  const [store] = useState(createStore);
  return <Context.Provider value={store}>{children}</Context.Provider>;
}
export function useWorkspaceValue<T,>(key: string, initial: T): [T, (update: SetStateAction<T>) => void] {
  const context = useContext(Context), [fallbackStore] = useState(createStore);
  const store = context ?? fallbackStore, fallback = useRef(initial);
  const read = useCallback(() => (store.get(key) as T | undefined) ?? fallback.current, [store, key]);
  const value = useSyncExternalStore(store.subscribe, read);
  const set = useCallback((update: SetStateAction<T>) => store.set(key, typeof update === "function" ? (update as (old: T) => T)(read()) : update), [key, read, store]);
  return [value, set];
}
export const analysisKey = (topic: string, field: string) => `analysis:${topic}:${field}`;

type Position = { top: number; focus: { tag: string; label: string; text: string; index: number; offset: number } | null };
export function useReadingPosition(topic: string, tab: string) {
  const root = useRef<HTMLDivElement>(null);
  const [positions, setPositions] = useWorkspaceValue<Record<string, Position>>(`reading:${topic}`, {});
  const latest = useRef(positions); latest.current = positions;
  useEffect(() => {
    const node = root.current;
    if (!node) return;
    const column = node.closest<HTMLElement>(".v2-main-column");
    const scroller = column && getComputedStyle(column).height === `${window.innerHeight}px` ? column : document.documentElement;
    const remembered = latest.current[tab];
    let top = remembered?.top ?? scroller.scrollTop;
    let active = remembered?.focus ?? null, restored = !remembered, stopped = false;
    const controls = () => [...node.querySelectorAll<HTMLElement>("button,input,textarea,select,summary,a,[tabindex]")].filter(el => !el.closest(".v2-topic-header"));
    const restore = () => {
      if (restored || stopped || !remembered) return;
      const focus = remembered.focus;
      const matches = focus ? controls().filter(el => el.tagName === focus.tag && (el.getAttribute("aria-label") ?? "") === focus.label && (focus.label ? true : el.textContent === focus.text)) : [];
      if (focus && !matches[focus.index]) return; // Async records must arrive before focus restoration.
      const target = matches[focus?.index ?? 0];
      target?.focus({ preventScroll: true });
      const destination = target && focus ? scroller.scrollTop + target.getBoundingClientRect().top - focus.offset : remembered.top;
      scroller.scrollTop = destination;
      top = scroller.scrollTop;
      if (Math.abs(scroller.scrollTop - destination) < 2) restored = true;
    };
    const observer = new MutationObserver(() => requestAnimationFrame(restore));
    observer.observe(node, { childList: true, subtree: true });
    const frame = requestAnimationFrame(restore);
    const focusIn = (event: FocusEvent) => {
      const el = event.target as HTMLElement;
      if (!controls().includes(el) || !restored) return;
      const label = el.getAttribute("aria-label") ?? "", text = el.textContent ?? "";
      active = { tag: el.tagName, label, text, offset: el.getBoundingClientRect().top, index: controls().filter(x => x.tagName === el.tagName && (x.getAttribute("aria-label") ?? "") === label && (label ? true : x.textContent === text)).indexOf(el) };
    };
    const scroll = () => {
      if (!restored) return;
      top = scroller.scrollTop;
      const el = document.activeElement as HTMLElement | null;
      // Navigation can scroll the old editor out of view before route cleanup.
      // Preserve its last visible offset instead of restoring a now-hidden focus.
      if (active && el && controls().includes(el) && el.tagName === active.tag && (el.getAttribute("aria-label") ?? "") === active.label) {
        const offset = el.getBoundingClientRect().top;
        if (offset >= 0 && offset < window.innerHeight) active = { ...active, offset };
      }
    };
    const interrupted = () => { restored = true; };
    node.addEventListener("focusin", focusIn);
    node.addEventListener("pointerdown", interrupted);
    node.addEventListener("keydown", interrupted);
    scroller.addEventListener("scroll", scroll);
    return () => {
      stopped = true; observer.disconnect(); cancelAnimationFrame(frame); node.removeEventListener("focusin", focusIn);
      scroller.removeEventListener("scroll", scroll);
      node.removeEventListener("pointerdown", interrupted); node.removeEventListener("keydown", interrupted);
      if (restored) setPositions(old => ({ ...old, [tab]: { top, focus: active } }));
    };
  }, [topic, tab, setPositions]);
  return root;
}
