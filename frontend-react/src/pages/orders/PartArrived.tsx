// P3-05 — "Your part has arrived". The server flags a job waiting for parts when its part comes in
// (services/part_arrivals). The job shows it until someone texts the customer, says "Got it", or the
// job moves on. The customer text is only ever sent when a person taps Send.
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { buttonClass } from "../../components/Button";
import { Badge } from "../../components/Card";
import { M } from "../../components/Shell";
import { saveFailed } from "../../lib/notice";

export type PartArrival = {
  alert: { id: string; parts: string; created_at?: string | null } | null;
  offer?: { text: string; can_send: boolean; channel?: "sms" | "email" | null; reason: string | null };
};

/** The job's live "part arrived" alert, if any. Loaded again when `refreshKey` changes (the job's status:
 * moving the job on clears it). */
export function usePartArrival(orderId: string, refreshKey?: string) {
  const [data, setData] = useState<PartArrival | null>(null);
  const load = useCallback(() => {
    api.get<PartArrival>(`/part-arrivals/order/${orderId}`).then(setData).catch(() => setData(null));
  }, [orderId]);
  useEffect(() => { load(); }, [load, refreshKey]);
  return { data, reload: load };
}

/** {order_id: "iPhone 13 screen"} for the jobs on screen, loaded again when `refreshKey` changes. */
export function usePartArrivedFlags(ids: string[], refreshKey?: unknown) {
  const [flags, setFlags] = useState<Record<string, string>>({});
  const key = ids.join(",");
  useEffect(() => {
    if (!key) { setFlags({}); return; }
    let live = true;
    const all = key.split(","), chunks: string[][] = [];
    for (let i = 0; i < all.length; i += 100) chunks.push(all.slice(i, i + 100));
    Promise.all(chunks.map((c) => api.get<{ items: Record<string, string> }>(`/part-arrivals/flags?ids=${encodeURIComponent(c.join(","))}`)
      .then((r) => r.items || {}).catch(() => ({}))))
      .then((parts) => { if (live) setFlags(Object.assign({}, ...parts)); });
    return () => { live = false; };
  }, [key, refreshKey]);
  return flags;
}

/** The small flag on a work orders row or board card. */
export function PartArrivedTag({ parts }: { parts?: string }) {
  if (!parts) return null;
  const label = `Part arrived: ${parts}`;
  return (
    <span className="inline-flex" title={label} aria-label={label}>
      <Badge tone="success" size="sm" className="gap-0.5"><M n="inventory_2" c="text-xs" />Part arrived</Badge>
    </span>
  );
}

/** The alert on the job, with the ready-made customer text. */
export function PartArrivedBanner({ data, onDone, onFlash, readOnly = false }: {
  data: PartArrival; onDone: () => void; onFlash?: (m: string, tone?: "warn") => void;
  readOnly?: boolean;   // view-only drawer: the news, without the text / dismiss actions
}) {
  const [busy, setBusy] = useState<null | "text" | "dismiss">(null);
  if (!data.alert) return null;
  const a = data.alert, offer = data.offer;
  const send = async () => {
    setBusy("text");
    try {
      const r = await api.post<{ delivery?: { status?: string; message?: string } }>(`/part-arrivals/${a.id}/text`, {});
      onFlash?.(r.delivery?.message || "Sent", r.delivery?.status === "sent" ? undefined : "warn");
      onDone();
    } catch (e) {
      saveFailed("send the text")(e);
    } finally { setBusy(null); }
  };
  const dismiss = async () => {
    setBusy("dismiss");
    try { await api.post(`/part-arrivals/${a.id}/dismiss`, {}); onDone(); }
    catch (e) { saveFailed("clear this")(e); }
    finally { setBusy(null); }
  };
  const canSend = !!offer?.can_send;
  // Text first; email when texting can't reach the customer. Greyed: the neutral label and the reason.
  const label = !canSend ? "Send to the customer" : offer?.channel === "email" ? "Email the customer" : "Text the customer";
  return (
    <div role="region" aria-label="Part arrived" className="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-3 space-y-2">
      <p className="flex items-center gap-1.5 text-xs font-semibold text-emerald-900">
        <M n="inventory_2" c="text-sm text-emerald-700" />Part arrived: {a.parts}
      </p>
      {offer && !readOnly && (
        <p className="text-xs text-ink-secondary bg-white border border-emerald-100 rounded-lg px-2.5 py-2">{offer.text}</p>
      )}
      {!readOnly && <div className="flex flex-wrap items-center gap-2">
        {offer && (
          <button type="button" onClick={send} disabled={!canSend || !!busy} title={canSend ? undefined : offer.reason || undefined}
            className={buttonClass("primary", "md")}>
            <M n={offer.channel === "email" && canSend ? "mail" : "sms"} c="text-xs" />{busy === "text" ? "Sending…" : label}
          </button>
        )}
        <button type="button" onClick={dismiss} disabled={!!busy} className={buttonClass("secondary", "md")}>Got it</button>
        {offer && !canSend && offer.reason && <span className="text-xs text-ink-tertiary">{offer.reason}</span>}
      </div>}
    </div>
  );
}
