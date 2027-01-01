import { Lightbulb } from "lucide-react";
import type { ReactNode } from "react";
import { NumLink, Sk } from "./parts";

// The one plain sentence on top of a tab, with a quieter line under it. This is the Morning
// brief's front: the full brief (yesterday, today, worth a look) opens from "Full brief".
export default function Sentence({ text, textTo, sub, subTo, onBrief, loading, error, onRetry }: {
  text?: string | null; /** When the sentence itself is the thing to do, it opens the list. */ textTo?: string | null; sub?: ReactNode; subTo?: string | null; onBrief?: () => void; loading?: boolean; error?: boolean; onRetry?: () => void;
}) {
  if (!loading && !error && !text) return null;
  return (
    <div className="flex items-start gap-3 px-1 py-1" aria-busy={loading || undefined}>
      <Lightbulb aria-hidden className="mt-1 h-6 w-6 shrink-0 text-primary" />
      <div className="min-w-0">
        {loading ? <><Sk className="mt-1 h-6 w-[28rem] max-w-full" /><Sk className="mt-2.5 h-3.5 w-64 max-w-[70%]" /></>
          : error ? <p role="alert" className="py-1 text-sm text-ink-secondary">The summary didn't load. <button type="button" onClick={onRetry} className="hit44 font-medium text-primary hover:underline">Try again</button></p>
          : <>
            <p className="text-xl font-semibold leading-7 text-ink-primary max-sm:text-title">{textTo ? <NumLink to={textTo}>{text}</NumLink> : text}</p>
            {(sub || onBrief) && (
              <p className="mt-0.5 text-sm text-ink-secondary">
                {sub && <NumLink to={subTo}>{sub}</NumLink>}
                {onBrief && <button type="button" onClick={onBrief} className={`hit44 text-label font-medium text-primary hover:underline ${sub ? "ml-2.5" : ""}`}>Full brief</button>}
              </p>
            )}
          </>}
      </div>
    </div>
  );
}
