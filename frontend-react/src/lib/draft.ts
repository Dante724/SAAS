// What someone is typing, kept outside the box they type it in: the box can close, fold or move to
// another tab and the words are still there when it opens again. Whoever owns the screen makes the
// draft and can ask it, before closing, whether anything is still unsaved.
import { useSyncExternalStore } from "react";

export type Draft<T> = { get: () => T; set: (next: Partial<T>) => void; subscribe: (heard: () => void) => () => void };

export function newDraft<T extends object>(initial: T): Draft<T> {
  let now = initial;
  const listeners = new Set<() => void>();
  return {
    get: () => now,
    set: (next) => { now = { ...now, ...next }; listeners.forEach((heard) => heard()); },
    subscribe: (heard) => { listeners.add(heard); return () => { listeners.delete(heard); }; },
  };
}

/** The draft, or one part of it: only a change to that part draws the reader again. */
export function useDraft<T extends object>(draft: Draft<T>): T;
export function useDraft<T extends object, P>(draft: Draft<T>, part: (now: T) => P): P;
export function useDraft<T extends object>(draft: Draft<T>, part?: (now: T) => unknown): unknown {
  return useSyncExternalStore(draft.subscribe, () => (part ? part(draft.get()) : draft.get()));
}
