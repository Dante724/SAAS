import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { buttonClass } from "../components/Button";
import { Field, Input, Select } from "../components/Field";
import { api } from "../api/client";

// Promise-based, in-app replacements for native window.confirm / alert / prompt — styled with the
// app's design tokens and non-blocking. Each mounts a transient portal and resolves on action, so a
// call site changes by ~one line:
//   if (!confirm(msg)) return;            →  if (!(await confirmDialog(msg))) return;
//   alert(msg)                            →  await alertDialog(msg);
//   const v = prompt(msg);                →  const v = await promptDialog(msg);

type ConfirmOpts = { title?: string; confirmLabel?: string; cancelLabel?: string; danger?: boolean; safeFirst?: boolean };
// safeFirst: the cancel choice is the main (blue, first, focused) button — for "leave and lose edits?" prompts,
// so Enter or a quick click keeps the user's work.
type PromptOpts = { title?: string; defaultValue?: string; placeholder?: string; confirmLabel?: string; type?: "text" | "password" };

function mount(render: (close: () => void) => any) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const close = () => { root.unmount(); host.remove(); };
  root.render(render(close));
}

const overlay = "fixed inset-0 z-[200] flex items-center justify-center p-4";
const scrim = "absolute inset-0 bg-ink-primary/40";
const card = "relative bg-white rounded-2xl shadow-menu border border-slate-200 w-full max-w-sm p-5 space-y-4";
const btnGhost = buttonClass("secondary");
const btnMain = (danger?: boolean) => buttonClass(danger ? "dangerSolid" : "primary");
// Footers: the main button comes first, on the left (the app's rule for every drawer and pop-up).
const footer = "flex flex-wrap gap-2";
/** The same frame for a small form dialog that lives in a screen (overlay, scrim, card, footer). */
export const dialogLook = { overlay, scrim, card, footer };

export function confirmDialog(message: string, opts: ConfirmOpts = {}): Promise<boolean> {
  return new Promise((resolve) => {
    mount((close) => {
      const done = (v: boolean) => { close(); resolve(v); };
      return (
        <div className={overlay}>
          <div className={scrim} aria-hidden="true" onClick={() => done(false)} />
          <div className={card} role="alertdialog" aria-modal="true" aria-label={opts.title || message}>
            {opts.title && <h3 className="text-sm font-semibold text-ink-primary">{opts.title}</h3>}
            <p className="text-xs text-ink-secondary whitespace-pre-line">{message}</p>
            <div className={footer}>
              {opts.safeFirst ? (<>
                <button autoFocus onClick={() => done(false)} className={btnMain()}>{opts.cancelLabel || "Cancel"}</button>
                <button className={btnGhost} onClick={() => done(true)}>{opts.confirmLabel || "Confirm"}</button>
              </>) : (<>
                <button autoFocus onClick={() => done(true)} className={btnMain(opts.danger)}>{opts.confirmLabel || "Confirm"}</button>
                <button className={btnGhost} onClick={() => done(false)}>{opts.cancelLabel || "Cancel"}</button>
              </>)}
            </div>
          </div>
        </div>
      );
    });
  });
}

export function alertDialog(message: string, title?: string): Promise<void> {
  return new Promise((resolve) => {
    mount((close) => {
      const done = () => { close(); resolve(); };
      return (
        <div className={overlay}>
          <div className={scrim} aria-hidden="true" onClick={done} />
          <div className={card} role="alertdialog" aria-modal="true" aria-label={title || message}>
            {title && <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>}
            <p className="text-xs text-ink-secondary whitespace-pre-line">{message}</p>
            <div className={footer}><button autoFocus className={btnMain()} onClick={done}>OK</button></div>
          </div>
        </div>
      );
    });
  });
}

export function promptDialog(message: string, opts: PromptOpts = {}): Promise<string | null> {
  return new Promise((resolve) => {
    mount((close) => {
      const done = (v: string | null) => { close(); resolve(v); };
      let val = opts.defaultValue || "";
      return (
        <div className={overlay}>
          <div className={scrim} aria-hidden="true" onClick={() => done(null)} />
          <div className={card} role="dialog" aria-modal="true" aria-label={opts.title || message}>
            {opts.title && <h3 className="text-sm font-semibold text-ink-primary">{opts.title}</h3>}
            <p className="text-xs text-ink-secondary whitespace-pre-line">{message}</p>
            <input autoFocus defaultValue={val} placeholder={opts.placeholder} type={opts.type || "text"}
              autoComplete={opts.type === "password" ? "current-password" : undefined}
              onChange={(e) => { val = e.target.value; }}
              onKeyDown={(e) => { if (e.key === "Enter") done(val); if (e.key === "Escape") done(null); }}
              className="glass-input w-full rounded-xl h-9 px-3 text-sm" />
            <div className={footer}>
              <button onClick={() => done(val)} className={btnMain()}>{opts.confirmLabel || "OK"}</button>
              <button className={btnGhost} onClick={() => done(null)}>Cancel</button>
            </div>
          </div>
        </div>
      );
    });
  });
}

type SelectOpts = { title?: string; confirmLabel?: string; allowOther?: boolean; danger?: boolean; required?: boolean };

// Pick one of `options` (plus free text when allowOther). Resolves to the chosen string,
// "" when the user confirms without choosing (unless `required`: then it asks again), or null
// when they back out.
export function selectDialog(message: string, options: string[], opts: SelectOpts = {}): Promise<string | null> {
  return new Promise((resolve) => {
    mount((close) => {
      const done = (v: string | null) => { close(); resolve(v); };
      let val = "";
      let other = "";
      return (
        <div className={overlay}>
          <div className={scrim} aria-hidden="true" onClick={() => done(null)} />
          <div className={card} role="dialog" aria-modal="true" aria-label={opts.title || message} data-sel-dialog>
            {opts.title && <h3 className="text-sm font-semibold text-ink-primary">{opts.title}</h3>}
            <p className="text-xs text-ink-secondary whitespace-pre-line">{message}</p>
            <div className="max-h-64 overflow-y-auto space-y-1">
              {options.map((o) => (
                <label key={o} className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-sm text-ink-primary">
                  <input type="radio" name="sel-dialog" className="accent-primary" onChange={() => { val = o; }} />{o}
                </label>
              ))}
              {opts.allowOther && (
                <label className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 text-sm text-ink-primary">
                  <input type="radio" name="sel-dialog" className="accent-primary" onChange={() => { val = "__other__"; }} />
                  <input placeholder="Other…" onFocus={(e) => { val = "__other__"; (e.currentTarget.previousSibling as HTMLInputElement).checked = true; }}
                    onChange={(e) => { other = e.target.value; }} className="glass-input flex-1 rounded-lg px-2 py-1 text-sm" />
                </label>
              )}
            </div>
            {opts.required && <p data-sel-error role="alert" className="text-xs font-semibold text-rose-600 empty:hidden" />}
            <div className={footer}>
              <button onClick={(e) => {
                const v = val === "__other__" ? other.trim() : val;
                if (opts.required && !v) {
                  const err = e.currentTarget.closest("[data-sel-dialog]")?.querySelector("[data-sel-error]");
                  if (err) err.textContent = "Choose one, or type your own, to continue.";
                  return;
                }
                done(v);
              }}
                className={btnMain(opts.danger)}>
                {opts.confirmLabel || "OK"}</button>
              <button className={btnGhost} onClick={() => done(null)}>Back</button>
            </div>
          </div>
        </div>
      );
    });
  });
}

// ── A manager's PIN (security fix wave, PR C2) ───────────────────────────────────────────────
// Shown ONLY when someone goes over their limit (a discount over their max %, a price change their
// role may only make with approval, or a refund in another payment type than the money came in).
// A manager standing at the till picks their name, enters their own PIN and a short reason; the
// server answers with a one-time approval for exactly this request, which the caller re-sends.

export type ApprovalAsk = {
  /** The server's plain sentence, e.g. "This discount (30%) is over your 25% limit. …" */
  message: string;
  /** sale.discount | sale.price | refund.other_tender, as the server named it. */
  action: string;
  /** The same body the sale or refund will be sent with: the server works the request out from it. */
  body: unknown;
  /** The discount % asked for, so only managers whose limit covers it are listed. */
  pct?: number | null;
};

/** What a 403/409 "needs_approval" answer asks for, or null for any other error. */
export function approvalNeeded(e: unknown): { action: string; message: string; pct: number | null } | null {
  try {
    const d = JSON.parse(String((e as { body?: unknown })?.body ?? ""))?.detail;
    if (d && typeof d === "object" && d.code === "needs_approval" && typeof d.action === "string") {
      return { action: d.action, message: String(d.message || "This needs a manager's PIN."), pct: typeof d.requested_pct === "number" ? d.requested_pct : null };
    }
  } catch { /* not JSON */ }
  return null;
}

/** Resolves to the approval id, or null when the person backs out. */
export function managerApprovalDialog(ask: ApprovalAsk): Promise<string | null> {
  return new Promise((resolve) => {
    mount((close) => <ManagerApproval ask={ask} done={(v) => { close(); resolve(v); }} />);
  });
}

function ManagerApproval({ ask, done }: { ask: ApprovalAsk; done: (approvalId: string | null) => void }) {
  const [people, setPeople] = useState<{ id: string; name: string }[] | null>(null);
  const [who, setWho] = useState("");
  const [pin, setPin] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const q = new URLSearchParams({ action: ask.action });
    if (ask.pct != null && ask.pct > 0) q.set("pct", String(Math.min(100, Math.round(ask.pct * 100) / 100)));
    api.get<{ items: { id: string; name: string }[] }>(`/manager-approvals/approvers?${q}`)
      .then((r) => { const items = r.items || []; setPeople(items); if (items.length === 1) setWho(items[0].id); })
      .catch((e: any) => { setPeople([]); setErr(e?.message || "Couldn't load who can approve this. Try again."); });
  }, [ask.action, ask.pct]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") done(null); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [done]);

  async function approve() {
    if (!who) { setErr("Choose the manager who is approving."); return; }
    if (!/^\d{4,6}$/.test(pin.trim())) { setErr("Enter the manager's PIN: 4 to 6 digits."); return; }
    if (!reason.trim()) { setErr("Add a short reason, like \"Loyal customer\"."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.post<{ approval_id: string }>("/manager-approvals", { action: ask.action, approver_id: who, pin: pin.trim(), reason: reason.trim(), body: ask.body });
      done(r.approval_id);
    } catch (e: any) {
      setErr(e?.message || "Couldn't approve it. Try again.");
      setPin("");
      setBusy(false);
    }
  }

  const none = people !== null && people.length === 0;
  return (
    <div className={overlay}>
      <div className={scrim} aria-hidden="true" onClick={() => done(null)} />
      <div className={card} role="dialog" aria-modal="true" aria-labelledby="mgr-approval-title">
        <h3 id="mgr-approval-title" className="text-sm font-semibold text-ink-primary">A manager's PIN is needed</h3>
        <p className="text-xs text-ink-secondary whitespace-pre-line">{ask.message}</p>
        {none ? (
          <p className="text-xs text-ink-tertiary">No one here can approve this yet. A manager needs a PIN, set in their profile.</p>
        ) : (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void approve(); }}>
            <Field label="Manager" htmlFor="mgr-approval-who">
              <Select id="mgr-approval-who" value={who} onChange={(e) => setWho(e.target.value)} disabled={people === null}>
                <option value="">{people === null ? "Loading…" : "Choose a manager"}</option>
                {(people || []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </Select>
            </Field>
            <Field label="Their PIN" htmlFor="mgr-approval-pin">
              <Input id="mgr-approval-pin" type="password" inputMode="numeric" autoComplete="off" maxLength={6}
                value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))} />
            </Field>
            <Field label="Reason" htmlFor="mgr-approval-reason">
              <Input id="mgr-approval-reason" maxLength={300} placeholder="Like: price match, loyal customer" value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
          </form>
        )}
        {err && <p role="alert" className="rounded-xl text-xs px-3 py-2 border bg-rose-50 border-rose-100 text-rose-700">{err}</p>}
        <div className={footer}>
          <button type="button" onClick={() => void approve()} disabled={busy || none || people === null} className={btnMain()}>{busy ? "Checking…" : "Approve"}</button>
          <button type="button" className={btnGhost} onClick={() => done(null)}>Cancel</button>
        </div>
        <p className="text-2xs text-ink-tertiary">Approves this once, for this request only.</p>
      </div>
    </div>
  );
}
