import { useEffect, useState } from "react";
import Drawer from "../../components/Drawer";
import { M } from "../../components/Shell";
import SkeletonRows from "../../components/SkeletonRows";
import { theadRowClass } from "../../components/Table";
import { buttonClass } from "../../components/Button";
import { api } from "../../api/client";
import LockNote from "../../components/LockNote";
import { permName } from "../../components/permissionText";

const DELETE_PERM = "Delete and merge contacts";

// P2-14: contacts deleted in the last 30 days. Each one comes back with its own record (and its
// tags) when restored. Same right as delete; the server only lists what this person could delete.
export type DeletedContact = {
  client_id: string; name: string; phone?: string | null; email?: string | null;
  deleted_at: string | null; deleted_by: string | null; days_left: number;
};

export function daysLeftText(n: number): string {
  if (n <= 0) return "Goes today";
  return n === 1 ? "1 day left" : `${n} days left`;
}

export function deletedOn(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export default function RecentlyDeletedDrawer({ canRestore, onClose, onRestored }: {
  canRestore: boolean; onClose: () => void; onRestored: (name: string, dropped: string[]) => void;
}) {
  const [items, setItems] = useState<DeletedContact[] | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  function load() {
    api.get<{ items: DeletedContact[] }>("/clients/recently-deleted")
      .then((r) => setItems(r.items || []))
      .catch((e: any) => { setItems([]); setErr(e?.message || "Couldn't load recently deleted contacts."); });
  }
  useEffect(() => { if (canRestore) load(); else setItems([]); }, [canRestore]);
  async function restore(c: DeletedContact) {
    setBusy(c.client_id); setErr("");
    try {
      const r = await api.post<{ links_not_restored?: string[] }>(`/clients/recently-deleted/${c.client_id}/restore`, {});
      setItems((xs) => (xs || []).filter((x) => x.client_id !== c.client_id));
      onRestored(c.name, r?.links_not_restored || []);
    } catch (e: any) { setErr(e?.message || "Couldn't restore this contact."); }
    finally { setBusy(null); }
  }
  return (
    <Drawer title="Recently deleted" label="Recently deleted contacts" onClose={onClose} size="lg"
      sub="Deleted contacts stay here for 30 days. Restore brings one back with its tags."
      footer={<button onClick={onClose} className={buttonClass("secondary", "md")}>Close</button>}>
      {!canRestore && <LockNote testId="deleted-denied">Recently deleted contacts appear here once you have {permName(DELETE_PERM)}, the same right as deleting them.</LockNote>}
      {err && <p role="alert" className="text-xs font-semibold text-status-overdue-ink">{err}</p>}
      <div className="rounded-2xl border border-slate-200/90 overflow-hidden">
        <table className="w-full text-left border-collapse text-xs">
          <thead><tr className={theadRowClass}>
            <th className="py-3 px-4">Name</th><th className="py-3 px-4">Deleted</th>
            <th className="py-3 px-4">By</th><th className="py-3 px-4">Days left</th><th className="py-3 px-4 w-28"><span className="sr-only">Restore</span></th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
            {items == null && <SkeletonRows cols={5} />}
            {items?.length === 0 && canRestore && (
              <tr><td colSpan={5} className="py-10 px-4 text-center text-ink-tertiary">Nothing deleted in the last 30 days.</td></tr>
            )}
            {items?.map((c) => (
              <tr key={c.client_id} data-testid="deleted-row">
                <td className="py-3 px-4">
                  <div className="font-semibold text-ink-primary">{c.name || "—"}</div>
                  {(c.phone || c.email) && <div className="text-ink-tertiary">{[c.phone, c.email].filter(Boolean).join(" · ")}</div>}
                </td>
                <td className="py-3 px-4 whitespace-nowrap tabular-nums">{deletedOn(c.deleted_at)}</td>
                <td className="py-3 px-4">{c.deleted_by || "—"}</td>
                <td className={`py-3 px-4 whitespace-nowrap tabular-nums ${c.days_left <= 3 ? "text-amber-700 font-semibold" : ""}`}>{daysLeftText(c.days_left)}</td>
                <td className="py-2 px-4 text-right">
                  <button onClick={() => restore(c)} disabled={busy !== null} className={buttonClass("secondary", "sm")}>
                    <M n="history" c="text-sm" />{busy === c.client_id ? "Restoring…" : "Restore"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Drawer>
  );
}
