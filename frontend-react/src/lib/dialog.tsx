import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { buttonClass } from "../components/Button";
import Dialog from "../components/Dialog";
import { Field, Input, Select } from "../components/Field";
import { api } from "../api/client";

// Promise-based, in-app replacements for native window.confirm / alert / prompt — styled with the
// app's design tokens and non-blocking. Each mounts a transient portal and resolves on action, so a
// call site changes by ~one line:
//   if (!confirm(msg)) return;            →  if (!(await confirmDialog(msg))) return;
//   alert(msg)                            →  await alertDialog(msg);
//   const v = prompt(msg);                →  const v = await promptDialog(msg);

type ConfirmOpts = { title?: string; confirmLabel?: string; cancelLabel?: string; danger?: boolean };
type PromptOpts = { title?: string; defaultValue?: string; placeholder?: string; confirmLabel?: string; type?: "text" | "password" };

function mount(render: (close: () => void) => any) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  let closed = false;
  // Escape can reach both a field's own key handler and the Dialog's: close only once.
  const close = () => { if (closed) return; closed = true; root.unmount(); host.remove(); };
  root.render(render(close));
}

// Above any drawer or page dialog that asked the question.
const Z = 200;
const btnGhost = buttonClass("secondary");
const btnMain = (danger?: boolean) => buttonClass(danger ? "dangerSolid" : "primary");
const body = "whitespace-pre-line";

export function confirmDialog(message: string, opts: ConfirmOpts = {}): Promise<boolean> {
  return new Promise((resolve) => {
    mount((close) => {
      let settled = false;
      const done = (v: boolean) => { if (settled) return; settled = true; close(); resolve(v); };
      return (
        <Dialog size="sm" role="alertdialog" z={Z} title={opts.title || "Please confirm"} label={opts.title || message}
          onClose={() => done(false)}
          footer={<>
            <button autoFocus onClick={() => done(true)} className={btnMain(opts.danger)}>{opts.confirmLabel || "Confirm"}</button>
            <button className={btnGhost} onClick={() => done(false)}>{opts.cancelLabel || "Cancel"}</button>
          </>}>
          <p className={body}>{message}</p>
        </Dialog>
      );
    });
  });
}

export function alertDialog(message: string, title?: string): Promise<void> {
  return new Promise((resolve) => {
    mount((close) => {
      let settled = false;
      const done = () => { if (settled) return; settled = true; close(); resolve(); };
      return (
        <Dialog size="sm" role="alertdialog" z={Z} title={title || "Notice"} label={title || message} onClose={done}
          footer={<button autoFocus className={btnMain()} onClick={done}>OK</button>}>
          <p className={body}>{message}</p>
        </Dialog>
      );
    });
  });
}

export function promptDialog(message: string, opts: PromptOpts = {}): Promise<string | null> {
  return new Promise((resolve) => {
    mount((close) => {
      let settled = false;
      const done = (v: string | null) => { if (settled) return; settled = true; close(); resolve(v); };
      let val = opts.defaultValue || "";
      return (
        <Dialog size="sm" z={Z} title={opts.title || "Please enter"} label={opts.title || message} onClose={() => done(null)}
          footer={<>
            <button onClick={() => done(val)} className={btnMain()}>{opts.confirmLabel || "OK"}</button>
            <button className={btnGhost} onClick={() => done(null)}>Cancel</button>
          </>}>
          <p className={body}>{message}</p>
          <input autoFocus defaultValue={val} placeholder={opts.placeholder} type={opts.type || "text"}
            autoComplete={opts.type === "password" ? "current-password" : undefined}
            onChange={(e) => { val = e.target.value; }}
            onKeyDown={(e) => { if (e.key === "Enter") done(val); if (e.key === "Escape") { e.stopPropagation(); done(null); } }}
            className="glass-input h-9 w-full rounded-xl px-3 text-sm" />
        </Dialog>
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
      let settled = false;
      const done = (v: string | null) => { if (settled) return; settled = true; close(); resolve(v); };
      let val = "";
      let other = "";
      let errEl: HTMLParagraphElement | null = null;
      return (
        <Dialog size="sm" z={Z} title={opts.title || "Choose one"} label={opts.title || message} onClose={() => done(null)}
          footer={<>
            <button onClick={() => {
              const v = val === "__other__" ? other.trim() : val;
              if (opts.required && !v) {
                if (errEl) errEl.textContent = "Choose one, or type your own, to continue.";
                return;
              }
              done(v);
            }}
              className={btnMain(opts.danger)}>
              {opts.confirmLabel || "OK"}</button>
            <button className={btnGhost} onClick={() => done(null)}>Back</button>
          </>}>
          <p className={body}>{message}</p>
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
                  onChange={(e) => { other = e.target.value; }} className="glass-input h-9 flex-1 rounded-xl px-2 text-sm" />
              </label>
            )}
          </div>
          {opts.required && <p ref={(n) => { errEl = n; }} role="alert" className="text-xs font-semibold text-rose-600 empty:hidden" />}
        </Dialog>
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
    <Dialog size="sm" z={Z} title="A manager's PIN is needed" onClose={() => done(null)}
      footer={<>
        <button type="button" onClick={() => void approve()} disabled={busy || none || people === null} className={btnMain()}>{busy ? "Checking…" : "Approve"}</button>
        <button type="button" className={btnGhost} onClick={() => done(null)}>Cancel</button>
      </>}>
        <p className={body}>{ask.message}</p>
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
        <p className="text-xs text-ink-tertiary">Approves this once, for this request only.</p>
    </Dialog>
  );
}
