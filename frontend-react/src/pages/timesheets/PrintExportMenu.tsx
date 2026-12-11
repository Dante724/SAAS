import { useState } from "react";
import { M } from "../../components/Shell";
import FloatingMenu from "../../components/FloatingMenu";
import { buttonClass } from "../../components/Button";
import { api, downloadAuthed } from "../../api/client";
import { printHtmlInFrame } from "../../lib/safeHtml";
import { rotaHtml, timesheetHtml, type Rota, type TimesheetDays } from "./printViews";

/**
 * P2-20: the Timesheets screen's one button for paper and spreadsheets, for the dates picked on
 * the screen: print the rota (everyone's planned shifts), print the timesheet (each person, each
 * day), or download that timesheet as CSV. The timesheet holds whoever the viewer may see (their
 * own time, or their payroll scope); there are no pay figures on it.
 */
export default function PrintExportMenu({ from, to, onError }: { from: string; to: string; onError: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const q = `date_from=${encodeURIComponent(from)}&date_to=${encodeURIComponent(to)}`;

  async function run(what: "rota" | "timesheet" | "csv") {
    if (busy) return;
    setOpen(false);
    setBusy(true);
    try {
      if (what === "rota") printHtmlInFrame(rotaHtml(await api.get<Rota>(`/schedules/rota?${q}`)));
      else if (what === "timesheet") printHtmlInFrame(timesheetHtml(await api.get<TimesheetDays>(`/schedules/timesheet-days?${q}`)));
      else await downloadAuthed(`/schedules/timesheet-days?${q}&format=csv`);
    } catch (e: any) {
      onError(e?.message || "Couldn't prepare that");
    } finally {
      setBusy(false);
    }
  }

  const row = "flex w-full min-h-10 items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm text-ink-primary hover:bg-slate-50";
  return (
    <>
      <button type="button" data-print-export aria-haspopup="menu" aria-expanded={open} disabled={busy}
        onClick={() => setOpen((v) => !v)} className={buttonClass("secondary", "md", "!h-[38px]")}>
        <M n="print" c="text-sm" />{busy ? "Preparing…" : "Print & export"}<M n="expand_more" c="text-sm" />
      </button>
      {open && (
        <FloatingMenu anchorSel="[data-print-export]" onClose={() => setOpen(false)} width={248}>
          <button type="button" role="menuitem" onClick={() => run("rota")} className={row}><M n="calendar_month" c="text-base text-ink-tertiary" />Print rota</button>
          <button type="button" role="menuitem" onClick={() => run("timesheet")} className={row}><M n="print" c="text-base text-ink-tertiary" />Print timesheet</button>
          <button type="button" role="menuitem" onClick={() => run("csv")} className={row}><M n="download" c="text-base text-ink-tertiary" />Download timesheet (CSV)</button>
          <p className="px-3 pb-1.5 pt-1 text-2xs text-ink-tertiary">For the dates above</p>
        </FloatingMenu>
      )}
    </>
  );
}
