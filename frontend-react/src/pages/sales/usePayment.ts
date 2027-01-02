// How a sale is paid at the till, for a new sale and for one saved to pay later: one cashbox, cash handed
// over with its change, or several cashboxes. The cashbox picked first takes whatever the others leave.
import { useEffect, useState } from "react";
import { round2, type Account } from "./types";

type Row = { key: number; accountId: string; amount: string };
export type Payment = ReturnType<typeof usePayment>;

/** The first cashbox picked more than once, or null (blank picks are ignored). */
function dupAccount(ids: string[]): string | null {
  const seen = new Set<string>();
  for (const id of ids) {
    if (!id) continue;
    if (seen.has(id)) return id;
    seen.add(id);
  }
  return null;
}
/** Another way to pay comes as the card first: the rest of a cash payment usually goes on the terminal. */
const nextOf = (accounts: Account[], used: Set<string | undefined>) =>
  accounts.find((a) => !used.has(a.id) && a.payment_option === "card") || accounts.find((a) => !used.has(a.id) && a.payment_option !== "cash") || accounts.find((a) => !used.has(a.id));

export function usePayment(accounts: Account[], picked: string, due: number, ready = true) {
  const [given, setGiven] = useState<{ text: string; due: number | null }>({ text: "", due: null });
  const cashGiven = given.text, setCashGiven = (text: string) => setGiven({ text, due: ready ? due : null });
  // Cash is for the total it was given for: when that changes (an item, a discount), it is asked for again.
  // Typed while the total was still being worked out, it is for the total that comes.
  useEffect(() => {
    if (ready) setGiven((g) => (!g.text || g.due === due ? g : g.due == null ? { ...g, due } : { text: "", due: null }));
  }, [ready, due, given]);
  const [rows, setRows] = useState<Row[]>([]);
  const [autoPick, setAutoPick] = useState("");
  const account = accounts.find((a) => a.id === picked);
  const isCash = account?.payment_option === "cash";
  const typed = Number(cashGiven);
  const tendered = isCash && cashGiven.trim() !== "" && Number.isFinite(typed) ? typed : null;
  // Cash short of what is due, with another way to pay set up, offers the rest on it in the same charge.
  const others = accounts.filter((a) => a.payment_option !== "cash" && a.id !== picked)
    .sort((a, b) => Number(b.payment_option === "card") - Number(a.payment_option === "card"));
  const auto = ready && rows.length === 0 && isCash && tendered != null && tendered > 0 && tendered + 0.005 < due && others.length > 0;
  const autoId = others.some((a) => a.id === autoPick) ? autoPick : others[0]?.id || "";
  const extras = rows.length ? rows.map((r) => ({ accountId: r.accountId, amount: round2(Number(r.amount) || 0) }))
    : auto ? [{ accountId: autoId, amount: round2(due - (tendered || 0)) }] : [];
  const split = extras.length > 0 && !!account;
  const rest = round2(due - extras.reduce((s, e) => s + e.amount, 0));
  const covered = split && rest <= 0.004;
  const dup = split ? dupAccount([picked, ...extras.map((e) => e.accountId)]) : null;
  const toTake = split ? rest : due;
  const short = ready && tendered != null && tendered + 0.005 < toTake;
  return {
    ready, accounts, account, isCash, cashGiven, setCashGiven, rows, setRows, others, auto, autoId, setAutoPick, extras, split, rest, covered, dup, short,
    bad: split && (covered || !!dup || extras.some((e) => !(e.amount > 0) || !e.accountId)),
    change: tendered != null && !short ? round2(Math.max(tendered - toTake, 0)) : null,
    canSplit: !!account && !auto && due > 0 && accounts.length > rows.length + 1,
    addRow: () => {
      const next = nextOf(accounts, new Set([picked, ...rows.map((r) => r.accountId)]));
      if (next) setRows((rs) => [...rs, { key: Date.now() + rs.length, accountId: next.id, amount: "" }]);
    },
    /** The first cashbox changed: a row already on it moves to another, so what shows is what is sent. */
    moved: (id: string) => setRows((rs) => rs.map((r) => r.accountId !== id ? r
      : { ...r, accountId: nextOf(accounts, new Set([id, ...rs.map((x) => x.accountId)]))?.id || "" })),
    reset: () => { setCashGiven(""); setRows([]); },
    /** What the server is sent. */
    body: (): Record<string, unknown> => split ? { account_id: null, cash_tendered: null, payments: [
      { account_id: picked, amount: rest, ...(tendered != null ? { cash_tendered: tendered } : {}) },
      ...extras.map((e) => ({ account_id: e.accountId, amount: e.amount })),
    ] } : { account_id: picked || null, cash_tendered: tendered },
  };
}
