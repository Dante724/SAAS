// One sign convention for client balances, used everywhere a balance is shown.
//   balance > 0  → the client OWES the shop
//   balance < 0  → the client is IN CREDIT (the shop owes them)
//   balance = 0  → settled
export type BalanceTone = "owes" | "credit" | "settled";
export type BalanceView = { label: "Owes" | "In credit" | "You owe" | "Settled"; amount: number; tone: BalanceTone; className: string };

const CLASS: Record<BalanceTone, string> = { owes: "text-rose-600", credit: "text-emerald-600", settled: "text-ink-tertiary" };

// supplierNet: the part of the balance that is supplier business (negative = the shop owes them for
// goods). One balance per contact, but money owed for goods isn't credit they can spend: "You owe".
export function balanceView(balance: number | null | undefined, supplierNet?: number | null): BalanceView {
  const b = Number(balance) || 0;
  // Treat sub-cent noise as settled so a float rounding error never reads as a debt.
  if (Math.abs(b) < 0.005) return { label: "Settled", amount: 0, tone: "settled", className: CLASS.settled };
  if (b > 0) return { label: "Owes", amount: b, tone: "owes", className: CLASS.owes };
  if ((Number(supplierNet) || 0) <= -0.005) return { label: "You owe", amount: -b, tone: "owes", className: CLASS.owes };
  return { label: "In credit", amount: -b, tone: "credit", className: CLASS.credit };
}

// The line under a balance that includes goods they supplied; "" when it doesn't.
export function supplierPart(supplierNet: number | null | undefined, money: (n: number) => string): string {
  const n = Number(supplierNet) || 0;
  return n <= -0.005 ? `Includes ${money(-n)} you owe them for goods` : "";
}
