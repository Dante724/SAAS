import type { ReactNode } from "react";
import { M } from "./Shell";

// The visible reason beside something greyed out for this role (owner rule: grey, don't hide,
// and always say why in text, never only in a hover tooltip). Grey box, lock icon, one sentence.
export default function LockNote({ children, className = "", testId }: { children: ReactNode; className?: string; testId?: string }) {
  return (
    <div role="note" data-testid={testId} className={`flex items-start gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-ink-secondary ${className}`}>
      <M n="lock" c="text-sm text-ink-tertiary" />
      <span>{children}</span>
    </div>
  );
}
