// P2-08: the transaction edit screen. Only category, comment and tags are sent; amount, date and
// account are shown read-only and never go in the request. A locked transaction (sent to QuickBooks)
// keeps Save visible, greyed, with the reason.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TransactionDrawer, { changeLines, lockText, lockedByRight } from "./TransactionDrawer";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

let detail: any;
let calls: { method: string; url: string; body?: any }[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const BASE = { id: "t1", txn_type: "income", amount: 80, account: "Till", account_id: "a1", actual_date: "2026-12-10T10:00:00",
  cash_flow_item_id: "c1", cash_flow_item: "Repairs", comment: "Walk-in", direction: "income", tags: [], sale_income: true,
  editable: true, locked_reason: null, attachments: [] };

beforeEach(() => {
  calls = []; detail = { ...BASE };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "PATCH") return reply({ ...detail, comment: "Phone case" });
    if (url.startsWith("/api/cash/transactions/t1/history")) return reply({ items: [] });
    if (url.startsWith("/api/cash/transactions/t1")) return reply(detail);
    if (url.startsWith("/api/cash/flow-items")) return reply({ items: [
      { id: "c1", name: "Repairs", direction: "income" }, { id: "c2", name: "Accessories", direction: "income" }, { id: "c3", name: "Rent", direction: "expense" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("TransactionDrawer", { timeout: 15000 }, () => {
  it("sends only category, comment and tags", async () => {
    const u = userEvent.setup();
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    const comment = await screen.findByLabelText("Comment", {}, { timeout: 5000 });
    await u.clear(comment); await u.type(comment, "Phone case");
    await u.click(screen.getByRole("button", { name: "Save changes" }));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url).toBe("/api/cash/transactions/t1");
    expect(Object.keys(patch.body).sort()).toEqual(["cash_flow_item_id", "comment", "tag_ids"]);
    expect(patch.body.comment).toBe("Phone case");
  });

  it("offers only categories of the same direction", async () => {
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    await screen.findByLabelText("Comment", {}, { timeout: 5000 });
    const select = screen.getByLabelText("Category") as HTMLSelectElement;
    const names = Array.from(select.querySelectorAll("option")).map((o) => o.textContent);
    expect(names).toContain("Accessories");
    expect(names).not.toContain("Rent");
  });

  it("keeps Remove on a file visible but greyed, with the reason (review 4)", async () => {
    detail = { ...BASE, remove_blocked_reason: "Already sent to QuickBooks",
      attachments: [{ id: "f1", url: "/api/media/b1", name: "slip.pdf", mime: "application/pdf", size_bytes: 2048 }] };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    const remove = await screen.findByRole("button", { name: "Remove slip.pdf" }, { timeout: 5000 });
    expect(remove).toBeDisabled();
    expect(remove).toHaveAttribute("title", "Already sent to QuickBooks");
    expect(screen.getByTestId("attachments-remove-lock")).toHaveTextContent("Remove is off. Already sent to QuickBooks.");
  });

  it("shows a switched-off current category without offering it", async () => {
    detail = { ...BASE, cash_flow_item_id: "old", cash_flow_item: "Old repairs" };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    await screen.findByLabelText("Comment", {}, { timeout: 5000 });
    const opt = Array.from((screen.getByLabelText("Category") as HTMLSelectElement).querySelectorAll("option"))
      .find((o) => o.value === "old")!;
    expect(opt.textContent).toBe("Old repairs (switched off)");
    expect(opt.disabled).toBe(true);
  });

  it("greys Save with the reason once sent to QuickBooks", async () => {
    detail = { ...BASE, editable: false, locked_reason: "Already sent to QuickBooks" };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    expect(await screen.findByTestId("txn-lock", {}, { timeout: 5000 })).toHaveTextContent("Already sent to QuickBooks");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  });

  it("leaves Save out, with no note, when the role can't correct transactions", async () => {
    detail = { ...BASE, editable: false, locked_reason: 'Needs the "Correct account transactions" right' };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    expect(await screen.findByLabelText("Fixed details", undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(screen.queryByTestId("txn-lock")).toBeNull();
  });

  it("shows category, comment and tags as plain text, with no greyed boxes, without the right (like Orderry)", async () => {
    detail = { ...BASE, editable: false, locked_reason: 'Needs the "Correct account transactions" right' };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    const details = await screen.findByLabelText("Details", undefined, { timeout: 5000 });
    expect(details).toHaveTextContent("Repairs");
    expect(details).toHaveTextContent("Walk-in");
    expect(screen.queryByLabelText("Category")).toBeNull();
    expect(screen.queryByLabelText("Comment")).toBeNull();
  });

  it("leaves Remove off a file, with no note, when the role can't correct transactions", async () => {
    detail = { ...BASE, editable: false, locked_reason: 'Needs the "Correct account transactions" right',
      remove_blocked_reason: 'Needs the "Correct account transactions" right',
      attachments: [{ id: "f1", url: "/api/media/b1", name: "slip.pdf", mime: "application/pdf", size_bytes: 2048 }] };
    render(<TransactionDrawer txnId="t1" onClose={() => {}} />);
    await screen.findByText("slip.pdf", undefined, { timeout: 5000 });
    expect(screen.queryByRole("button", { name: "Remove slip.pdf" })).toBeNull();
    expect(screen.queryByTestId("attachments-remove-lock")).toBeNull();
  });
});

describe("history and lock wording", () => {
  it("reads each change as from → to", () => {
    expect(changeLines({ id: "h", changes: { category: { from: "Repairs", to: "Accessories" }, tags: { from: [], to: ["VAT"] } } }))
      .toEqual(["Category: Repairs → Accessories", "Tags: none → VAT"]);
  });
  it("says why it can't be edited", () => {
    expect(lockText("Already sent to Xero")).toMatch(/^Already sent to Xero\. Change it there/);
    // a missing right gives no note: Save is left out instead (like Orderry)
    expect(lockText('Needs the "Correct account transactions" right')).toBeNull();
    expect(lockedByRight('Needs the "Correct account transactions" right')).toBe(true);
    expect(lockedByRight("Already sent to Xero")).toBe(false);
    expect(lockText(null)).toBeNull();
  });
});
