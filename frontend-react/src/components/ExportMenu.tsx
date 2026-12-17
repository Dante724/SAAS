// One quiet "Export" button with an Excel / CSV menu, in place of two coloured chips side by side.
import { useId, useState } from "react";
import FloatingMenu from "./FloatingMenu";
import { buttonClass } from "./Button";
import { M } from "./Shell";

// `disabledReason` says why it's grey (shown as its tooltip); pass it with `disabled`.
export default function ExportMenu({ onExport, disabled, disabledReason, busy, size = "sm" }: {
  onExport: (kind: "xlsx" | "csv") => void; disabled?: boolean; disabledReason?: string; busy?: boolean; size?: "sm" | "md";
}) {
  const [open, setOpen] = useState(false);
  const key = useId().replace(/[^a-zA-Z0-9]/g, "");
  const row = "flex w-full min-h-10 items-center rounded-lg px-3 py-2 text-left text-sm text-ink-primary hover:bg-slate-50";
  const pick = (k: "xlsx" | "csv") => { setOpen(false); onExport(k); };
  return (
    <>
      <button type="button" data-export-menu={key} aria-haspopup="menu" aria-expanded={open} disabled={disabled || busy}
        title={disabled && !busy && disabledReason ? disabledReason : undefined}
        onClick={() => setOpen((v) => !v)} className={buttonClass("secondary", size)}>
        {busy ? "Exporting…" : "Export"}<M n="expand_more" c="text-sm" />
      </button>
      {open && (
        <FloatingMenu anchorSel={`[data-export-menu="${key}"]`} onClose={() => setOpen(false)} width={200}>
          <button type="button" role="menuitem" onClick={() => pick("xlsx")} className={row}>Excel (.xlsx)</button>
          <button type="button" role="menuitem" onClick={() => pick("csv")} className={row}>CSV (.csv)</button>
        </FloatingMenu>
      )}
    </>
  );
}
