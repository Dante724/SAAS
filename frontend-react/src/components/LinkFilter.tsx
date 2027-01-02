import { X } from "lucide-react";

// A filter that came with a link (a number on Home, a row in Needs you). It shows on the page
// so people know why the list is short, and one click takes it off again. It lives in the
// address, not in the person's remembered filters, so those are still there afterwards.
export default function LinkFilter({ label, onClear, className = "" }: { label: string; onClear: () => void; className?: string }) {
  return (
    <div role="status" className={`inline-flex min-h-[34px] max-w-full items-center gap-2 rounded-md bg-blue-50 py-1 pl-3 pr-1 text-label text-ink-primary max-sm:min-h-[44px] ${className}`}>
      <span className="min-w-0 truncate"><span className="text-ink-secondary">Showing only: </span><span className="font-medium">{label}</span></span>
      <button type="button" onClick={onClear} aria-label={`Clear the filter: ${label}`} className="hit44 inline-flex h-7 shrink-0 items-center gap-1 rounded px-2 font-medium text-primary hover:bg-blue-100"><X aria-hidden className="h-3.5 w-3.5" />Clear</button>
    </div>
  );
}
