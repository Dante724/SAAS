import { useEffect, useRef, useState } from "react";
import Section from "../../components/Section";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import DateField from "../../components/DateField";
import { Badge } from "../../components/Card";
import { api, downloadAuthed } from "../../api/client";
import { confirmDialog } from "../../lib/dialog";
import { useMe } from "../../context/Me";
import { fmtDay } from "../../lib/serverTime";
import { money } from "./types";
import TeklySelect from "../../components/TeklySelect";
import { newKey } from "../../go/lib/photos";
import type { PayAccount } from "../../components/AccountPicker";
import { needsPermission } from "../../components/permissionText";

// Selling a card takes the customer's money; giving one free is an owner-level act (server: BE-8).
const NO_ISSUE = needsPermission("Take payments on jobs (cash, card, pay link)", "Selling a gift card");

// Customer › Loyalty › Gift cards (PR C2). A gift-card code is a bearer token, so staff see it
// masked ("GC-…1A2B"). A new card's full code is shown once, right after issuing, to copy or write
// on the card. The owner (or a role given the right) can export every full code; everyone else
// sees that action greyed with a hint.

const LABEL = "text-xs font-medium text-ink-secondary";
const INPUT = "glass-input rounded-xl px-3 py-2 text-sm";
const GHOST = buttonClass("secondary");
const PRIMARY = buttonClass("primary");

/** The cash account to preselect for a sold card: the one cash account in the shop's base currency
 * (no currency of its own = base). None, or several, and the user must pick: never the first
 * account in the list, which could be a bank or a foreign-currency till. */
export function defaultPaidInto(accounts: PayAccount[], baseCurrency?: string | null): string {
  const base = (baseCurrency || "").toUpperCase();
  const cash = (accounts || []).filter((a) => a.payment_option === "cash"
    && (!a.currency_code || !base || a.currency_code.toUpperCase() === base));
  return cash.length === 1 ? cash[0].id : "";
}

// "Paid by" before anyone chose: not an account and not a free card.
const PICK = "__pick";
export const PICK_ACCOUNT = "Pick which account was paid";

type Card = { id: string; code?: string; code_last4?: string | null; balance?: number; initial_value?: number; client_id?: string | null; active?: boolean; expires_at?: string | null };

/** What staff see for a card: always the last 4 only. */
export function maskedGiftCode(g: Card): string {
  return g.code_last4 ? `GC-…${g.code_last4}` : (g.code || "GC-…");
}

export default function GiftCardsSection({ clientId, canIssue, sym }: { clientId: string; canIssue: boolean; sym?: string }) {
  const { me, can } = useMe();
  // Same gate the server uses for listing and looking up cards (PR C1).
  const canSee = can("can_take_payments") || can("can_view_finance");
  const canExport = !!(me?.is_owner || me?.is_shop_owner || me?.permissions?.can_export_gift_card_codes === true);
  const [cards, setCards] = useState<Card[] | null>(null);
  const [open, setOpen] = useState(false);
  const [val, setVal] = useState("");
  const [exp, setExp] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [issued, setIssued] = useState<{ code: string; value: number } | null>(null);
  const [copied, setCopied] = useState(false);
  // QA 12-13 bug 14: "Paid by" — the cashbox the customer's money goes into (a sold card), or ""
  // for a free promotional card. Selling needs Take payments; a free card needs the settings right.
  const maySell = can("can_take_payments");
  const mayGive = can("can_manage_settings");
  const [accounts, setAccounts] = useState<PayAccount[]>([]);
  // Nothing is chosen for the user unless one cash account is the obvious one (defaultPaidInto);
  // someone who can't sell starts on Free, the only choice they have.
  const [paidBy, setPaidBy] = useState<string>(maySell ? PICK : "");
  // Until the accounts are in, "" would mean a free card that nobody chose: Issue waits instead.
  const [acctState, setAcctState] = useState<"loading" | "ok" | "failed">("loading");
  const issueKey = useRef<{ sent: string; key: string } | null>(null);
  const ACCOUNTS_FAILED = mayGive
    ? "Couldn't load the cash accounts, so the card can't be sold yet. You can still issue a free card, or close the form and try again."
    : "Couldn't load the cash accounts, so the card can't be sold yet. Close the form and try again.";
  useEffect(() => {
    if (!open || !maySell) return;
    setAcctState("loading");
    api.get<{ items: PayAccount[] }>("/cash/payment-accounts").then((r) => {
      const items = r.items || [];
      setAccounts(items);
      const pick = defaultPaidInto(items, me?.currency_code);
      setPaidBy((cur) => (cur === PICK && pick ? pick : cur));
      setAcctState("ok");
    }).catch(() => { setAccounts([]); setAcctState("failed"); setErr(ACCOUNTS_FAILED); });
  }, [open, maySell]);   // eslint-disable-line react-hooks/exhaustive-deps
  // Selling waits for the accounts; a free card never does (it needs no account).
  const waiting = maySell && paidBy !== "" && acctState !== "ok";
  const blockReason = maySell && acctState === "loading" && paidBy !== "" ? "Loading accounts…"
    : paidBy === PICK ? (acctState === "failed" ? ACCOUNTS_FAILED : PICK_ACCOUNT) : null;

  function reload() {
    if (!canSee) return;
    api.get<{ items: Card[] }>("/giftcards").then((r) => setCards((r.items || []).filter((g) => g.client_id === clientId)))
      .catch((e: any) => { setCards([]); setErr(e?.message || "Couldn't load the gift cards."); });
  }
  useEffect(reload, [clientId, canSee]);   // eslint-disable-line react-hooks/exhaustive-deps

  async function issue() {
    if (busy) return;
    const v = Number(val);
    if (!val || isNaN(v) || v <= 0) { setErr("Enter a gift card value greater than 0."); return; }
    if (waiting) { if (acctState === "failed") setErr(ACCOUNTS_FAILED); return; }
    if (paidBy === PICK) { setErr(PICK_ACCOUNT + "."); return; }
    // Expiry is optional: blank means it never expires. The code is generated on the server.
    const expires_at = exp ? new Date(`${exp}T23:59:59`).toISOString() : null;
    setBusy(true); setErr(null);
    try {
      if (!paidBy && !mayGive) { setErr(accounts.length ? "Pick the account the customer paid into." : "Add a cashbox in Cash first, so the money has somewhere to go."); setBusy(false); return; }
      const body = { value: v, client_id: clientId, expires_at, account_id: paidBy || null };
      // One Idempotency-Key per card: a double-click or a retry can't sell it (or take the money) twice.
      const sent = JSON.stringify(body);
      if (issueKey.current?.sent !== sent) issueKey.current = { sent, key: newKey() };
      const r = await api.postOnce<{ code?: string; code_full?: string }>("/giftcards", body, issueKey.current.key);
      issueKey.current = null;
      const full = r.code_full || r.code || "";
      if (full) { setIssued({ code: full, value: v }); setCopied(false); }
      setOpen(false); setVal(""); setExp("");
      reload();
    } catch (e: any) { setErr(e?.message || "Couldn't issue the gift card. Try again."); } finally { setBusy(false); }
  }

  async function copy() {
    if (!issued) return;
    try { await navigator.clipboard.writeText(issued.code); setCopied(true); }
    catch { setErr("Couldn't copy. Select the code and copy it by hand."); }
  }

  async function exportCodes() {
    const ok = await confirmDialog("Download every gift card's full code as a CSV file? Anyone with a code can spend the card, so keep the file safe. The export is noted in the activity log.",
      { title: "Export gift-card codes", confirmLabel: "Download" });
    if (!ok) return;
    try { await downloadAuthed("/giftcards/export.csv"); }
    catch (e: any) { setErr(e?.message || "Couldn't export the codes. Try again."); }
  }

  const exportBtn = (
    <button type="button" onClick={exportCodes} disabled={!canExport} className={GHOST}
      title={canExport ? undefined : "Only the owner can export full gift-card codes."}><M n="download" c="text-sm" />Export codes</button>
  );
  const actions = canIssue && open ? (
    <>
      <label className="flex items-center gap-1.5"><span className={LABEL}>Value</span>
        <input autoFocus aria-label="Value" value={val} onChange={(e) => setVal(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void issue(); if (e.key === "Escape") setOpen(false); }} inputMode="decimal" className={`w-24 ${INPUT} tabular-nums`} /></label>
      <span className={LABEL}>Expires</span>
      <DateField mode="date" label="Gift card expiry date" placeholder="Never" value={exp} onChange={setExp} />
      <label className="flex items-center gap-1.5"><span className={LABEL}>Paid by</span>
        <TeklySelect aria-label="Paid by" value={paidBy} onChange={(e) => setPaidBy(e.target.value)} className={INPUT}>
          {maySell && <option value={PICK} disabled>Pick an account</option>}
          {maySell && accounts.map((a) => <option key={a.id} value={a.id}>{a.name || "Account"}</option>)}
          <option value="" disabled={!mayGive}>{mayGive ? "Free (promotional card)" : "Free (promotional): needs “Manage company settings”"}</option>
        </TeklySelect></label>
      <button type="button" onClick={issue} disabled={busy || !!blockReason} title={blockReason || undefined} className={PRIMARY}>{blockReason === "Loading accounts…" ? blockReason : "Issue gift card"}</button>
      <button type="button" onClick={() => { setOpen(false); setVal(""); setExp(""); }} className={GHOST}>Cancel</button>
    </>
  ) : (
    <>
      <button type="button" onClick={() => setOpen(true)} disabled={busy || !canIssue} title={canIssue ? undefined : NO_ISSUE} className={`${GHOST} disabled:opacity-50`}><M n="add" c="text-sm" />Issue gift card</button>
      {canSee && exportBtn}
    </>
  );

  const pill = (g: Card) => (g.balance ?? 0) <= 0 ? <Badge tone="neutral" size="sm">Spent</Badge>
    : g.active ? <Badge tone="success" size="sm">Active</Badge> : <Badge tone="danger" size="sm">Inactive</Badge>;

  return (
    <Section title="Gift cards" label="Gift cards" meta={cards?.length || undefined} actions={actions}>
      <div className="space-y-2">
        {err && <div role="alert" className="rounded-xl text-xs px-3 py-2 border bg-rose-50 border-rose-100 text-rose-700">{err}</div>}
        {issued && (
          <section aria-label="New gift card code" className="rounded-xl border border-primary/20 bg-primary/5 p-3 space-y-2">
            <div className="text-xs text-ink-secondary">New gift card · {money(issued.value, sym)}</div>
            <div className="font-mono text-base font-semibold tracking-wide text-ink-primary select-all break-all">{issued.code}</div>
            <p className="text-2xs text-ink-tertiary">Shown once. Copy it or write it on the card now. Staff will see only the last 4 from now on.</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => setIssued(null)} className={PRIMARY}>I've noted it</button>
              <button type="button" onClick={copy} className={GHOST}><M n={copied ? "check" : "content_copy"} c="text-sm" />{copied ? "Copied" : "Copy"}</button>
            </div>
          </section>
        )}
        {!canSee ? <div className="text-xs text-ink-tertiary">Ask someone who takes payments to see gift cards.</div>
          : cards === null ? <div className="text-xs text-ink-tertiary">Loading…</div>
          : cards.length === 0 ? <div className="text-xs text-ink-tertiary">No gift cards for this customer.</div>
          : <div className="divide-y divide-slate-100">{cards.map((g) => (
            <div key={g.id} className="py-2 flex items-center gap-2">
              <span className="font-mono font-semibold text-ink-secondary text-xs">{maskedGiftCode(g)}</span>
              <span className="text-2xs text-ink-secondary">{money(g.balance ?? 0, sym)} left <span className="text-ink-tertiary">of {money(g.initial_value ?? 0, sym)}</span>{g.expires_at ? ` · expires ${fmtDay(g.expires_at) || ""}` : ""}</span>
              <div className="flex-1" />
              {pill(g)}
            </div>
          ))}</div>}
        {canSee && !canExport && <p className="text-2xs text-ink-tertiary">Only the owner can export full gift-card codes.</p>}
      </div>
    </Section>
  );
}
