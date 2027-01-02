// F19: the reorder list and forecast need "Manage inventory". The hub only offers the panel to roles
// with it (owner rule 22 Dec 2026, like Orderry: hide, don't grey). If the server still refuses, the
// table says there's nothing to show and no order button is offered.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: { location_id: "L1" }, loading: false, fmt: (n: any) => `${n ?? 0}` }),
}));

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const get = vi.fn();
vi.mock("../../api/client", async (orig) => {
  const real: any = await orig();
  return { ...real, api: { get: (...a: any[]) => get(...a), post: vi.fn(), postOnce: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() } };
});

import { ApiError, api } from "../../api/client";
import { NO_SUPPLIER_REASON, ReorderModal } from "./InventoryHub";
import { draftCount, jobsReason, lowReason, makeDraftLabel, onOrderNote, type ReorderRow } from "./reorderList";

describe("reorder panel", () => {
  beforeEach(() => get.mockReset());

  it("offers no order button when the server refuses the role (403)", async () => {
    get.mockImplementation((url: unknown) => String(url).includes("/inventory/reorder") ? Promise.reject(new ApiError(403, "Your role does not allow this action (can_manage_inventory)")) : Promise.resolve({ items: [] }));
    render(<ReorderModal onClose={() => {}} />);
    const note = await screen.findByTestId("reorder-denied");
    expect(note.textContent).toBe("Your role doesn't see reorder suggestions.");
    expect(note.textContent).not.toMatch(/permission|Manage inventory/);
    expect(screen.queryByRole("button", { name: /create draft pos/i })).toBeNull();
    expect(screen.queryByText(/Nothing is forecast to run out/)).toBeNull();
  });

  const low = (id: string) => ({ id, name: `Cable ${id}`, available: 0, min_stock: 3, suggested_qty: 3, reasons: ["low"], waiting_qty: 0, waiting_jobs: [], on_order: 0, open_drafts: [], supplier_id: "s1", supplier_name: "Acme" });
  const lists = (forecast: unknown[], list: unknown[]) => get.mockImplementation((url: unknown) => Promise.resolve(
    String(url).includes("forecast") ? { items: forecast } : String(url).includes("reorder-list") ? { items: list } : { items: [] }));

  it("opens on the list that has something, and an empty forecast points to what is under its minimum", async () => {
    lists([], [low("a"), low("b")]);
    render(<ReorderModal onClose={() => {}} />);
    expect(await screen.findByText("Cable a")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Reorder list" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("tab", { name: "Forecast" }));
    expect(screen.getByText(/2 products are at or under their minimum/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show them" }));
    expect(screen.getByText("Cable a")).toBeTruthy();
  });

  it("works as before for a buyer", async () => {
    get.mockImplementation((url: unknown) => Promise.resolve(String(url).includes("forecast")
      ? { items: [{ part_id: "p1", name: "Screen", suggest_qty: 2, supplier_id: "s1", supplier_name: "Acme", free: 1, days_left: 3 }] }
      : { items: [] }));
    render(<ReorderModal onClose={() => {}} />);
    await waitFor(() => expect(screen.getByText("Screen")).toBeTruthy());
    expect(screen.queryByTestId("reorder-denied")).toBeNull();
    const btn = screen.getByRole("button", { name: /create draft pos/i }) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    expect(btn.textContent).toBe("Create draft POs (1)");
  });

  // P2-06: a product with no default supplier can't become a PO here. It stays in the list, greyed,
  // unticked and unpickable, with the reason under its name (owner rule: grey with a reason, don't hide).
  it("greys out a product with no supplier and says why", async () => {
    get.mockImplementation((url: unknown) => Promise.resolve(String(url).includes("forecast")
      ? { items: [{ part_id: "p1", name: "Screen", suggest_qty: 2, supplier_id: "s1", supplier_name: "Acme", free: 1, days_left: 3 },
                  { part_id: "p2", name: "Glue", suggest_qty: 1, supplier_id: null, supplier_name: null, free: 0, days_left: 2 }] }
      : { items: [] }));
    render(<ReorderModal onClose={() => {}} />);
    const row = await screen.findByTestId("reorder-no-supplier");
    expect(row.textContent).toContain(NO_SUPPLIER_REASON);
    const box = row.querySelector("input[type=checkbox]") as HTMLInputElement;
    expect(box.disabled).toBe(true);
    expect(box.checked).toBe(false);
    const btn = screen.getByRole("button", { name: /create draft pos/i }) as HTMLButtonElement;
    expect(btn.textContent).toBe("Create draft POs (1)");
  });
});

// P3-10: the reorder list for one branch — what to buy and why, and "Make draft purchase order".

const row = (o: Partial<ReorderRow>): ReorderRow => ({
  id: "p1", name: "Screen", sku: null, available: 0, min_stock: 0, suggested_qty: 3, reasons: ["jobs"],
  waiting_qty: 3, waiting_jobs: [{ id: "o1", order_number: "W-101", qty: 2 }, { id: "o2", order_number: "W-102", qty: 1 }],
  on_order: 0, open_drafts: [], supplier_id: "s1", supplier_name: "Acme", ...o,
});
const LOCS = { items: [{ id: "L1", name: "Main" }, { id: "L2", name: "Branch Two" }] };
function mockList(items: ReorderRow[]) {
  get.mockImplementation((url: unknown) => {
    const u = String(url);
    if (u.includes("/staff/locations")) return Promise.resolve(LOCS);
    if (u.includes("/inventory/reorder-list")) return Promise.resolve({ items });
    if (u.includes("/inventory/suppliers")) return Promise.resolve({ items: [{ id: "s9", name: "Picked Co" }] });
    return Promise.resolve({ items: [] });
  });
}
async function openList() {
  render(<ReorderModal onClose={() => {}} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Reorder list" }));
}

describe("reorder list reasons", () => {
  it("says what to buy and why", () => {
    expect(jobsReason(row({}))).toBe("Buy 3: 2 jobs are waiting for it");
    expect(jobsReason(row({ suggested_qty: 1, waiting_jobs: [{ id: "o1", order_number: "W-1", qty: 1 }] }))).toBe("Buy 1: 1 job is waiting for it");
    expect(jobsReason(row({ suggested_qty: 0 }))).toBe("2 jobs are waiting for it");
    expect(lowReason({ available: 1, min_stock: 5 })).toBe("Below minimum: 1 of 5");
    expect(lowReason({ available: 0, min_stock: 0 })).toBe("Out of stock");
    expect(onOrderNote({ on_order: 2, open_drafts: [] })).toBe("2 already on order");
    expect(onOrderNote({ on_order: 2, open_drafts: [{ id: "x", po_number: "PO-00012" }] })).toBe("On draft PO-00012");
    expect(onOrderNote({ on_order: 0, open_drafts: [] })).toBeNull();
  });
  it("makes one draft per supplier", () => {
    const rows = [row({ id: "a", supplier_id: "s1" }), row({ id: "b", supplier_id: "s1" }), row({ id: "c", supplier_id: null }), row({ id: "d", supplier_id: "s2", suggested_qty: 0 })];
    const all = { a: true, b: true, c: true, d: true };
    expect(draftCount(rows, all, {})).toBe(1);
    expect(draftCount(rows, all, { c: "s3" })).toBe(2);
    expect(makeDraftLabel(1)).toBe("Make draft purchase order");
    expect(makeDraftLabel(2)).toBe("Make 2 draft purchase orders");
  });
});

describe("reorder list screen", () => {
  beforeEach(() => { get.mockReset(); (api.postOnce as any).mockReset?.(); perms.deny.clear(); });

  it("hides the button, with no permission note, when the role can't create purchase orders", async () => {
    perms.deny.add("can_create_purchase_orders");
    mockList([row({})]);
    await openList();
    await screen.findByTestId("reorder-jobs");
    expect(screen.queryByRole("button", { name: "Make draft purchase order" })).toBeNull();
    expect(screen.getByTestId("reorder-msg").textContent).toBe("");
    expect(screen.queryByRole("checkbox", { name: /^Order / })).toBeNull();   // nothing to tick without the right
  });

  it("shows waiting jobs with links, for the chosen branch", async () => {
    mockList([row({})]);
    await openList();
    const jobs = await screen.findByTestId("reorder-jobs");
    expect(jobs.textContent).toContain("Buy 3: 2 jobs are waiting for it");
    const links = jobs.querySelectorAll("a");
    expect([...links].map((a) => a.getAttribute("href"))).toEqual(["/orders?open=o1", "/orders?open=o2"]);
    expect(get.mock.calls.some(([u]) => String(u) === "/inventory/reorder-list?location_id=L1")).toBe(true);
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "L2" } });
    await waitFor(() => expect(get.mock.calls.some(([u]) => String(u) === "/inventory/reorder-list?location_id=L2")).toBe(true));
  });

  it("makes draft purchase orders from the chosen lines and says nothing was sent", async () => {
    mockList([row({})]);
    (api.postOnce as any).mockResolvedValue({ created: [{ po_number: "PO-00012" }], po_count: 1, needs_supplier: [], already_on_draft: [] });
    await openList();
    const btn = await screen.findByRole("button", { name: "Make draft purchase order" }) as HTMLButtonElement;
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(api.postOnce).toHaveBeenCalledWith("/inventory/reorder-list/draft-pos",
      { location_id: "L1", items: [{ part_id: "p1", qty: 3 }] }, expect.stringMatching(/^web-/)));
    expect((await screen.findByTestId("reorder-msg")).textContent).toContain("Made PO-00012 as draft. Nothing was sent.");
  });

  it("asks for a supplier on a line with none, then orders from the one picked", async () => {
    mockList([row({ supplier_id: null, supplier_name: null })]);
    (api.postOnce as any).mockResolvedValue({ created: [{ po_number: "PO-00013" }], po_count: 1, needs_supplier: [], already_on_draft: [] });
    await openList();
    const box = await screen.findByLabelText("Order Screen") as HTMLInputElement;
    expect(box.disabled).toBe(true);
    expect(box.title).toBe("Pick a supplier to order it.");
    const pick = await screen.findByLabelText("Supplier for Screen");
    await screen.findByRole("option", { name: "Picked Co" });
    fireEvent.change(pick, { target: { value: "s9" } });
    expect((screen.getByLabelText("Order Screen") as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Make draft purchase order" }));
    await waitFor(() => expect(api.postOnce).toHaveBeenCalledWith("/inventory/reorder-list/draft-pos",
      { location_id: "L1", items: [{ part_id: "p1", qty: 3, supplier_id: "s9" }] }, expect.stringMatching(/^web-/)));
  });

  it("greys a line that's already on a draft, with the reason", async () => {
    mockList([row({ suggested_qty: 0, on_order: 3, open_drafts: [{ id: "x", po_number: "PO-00012" }] })]);
    await openList();
    const box = await screen.findByLabelText("Order Screen") as HTMLInputElement;
    expect(box.disabled).toBe(true);
    expect(box.title).toBe("On draft PO-00012");
    expect(screen.getByText("On draft PO-00012")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Make draft purchase order" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("drops a slow answer for the branch you just left", async () => {
    let releaseL1: (v: any) => void = () => {};
    get.mockImplementation((url: unknown) => {
      const u = String(url);
      if (u.includes("/staff/locations")) return Promise.resolve(LOCS);
      if (u.endsWith("location_id=L1")) return new Promise((res) => { releaseL1 = res; });
      if (u.endsWith("location_id=L2")) return Promise.resolve({ items: [row({ id: "p2", name: "Battery" })] });
      return Promise.resolve({ items: [] });
    });
    (api.postOnce as any).mockResolvedValue({ created: [{ po_number: "PO-00020" }], needs_supplier: [], already_on_draft: [] });
    await openList();
    fireEvent.change(await screen.findByLabelText("Branch"), { target: { value: "L2" } });
    await screen.findByText("Battery");
    releaseL1({ items: [row({ id: "p1", name: "Screen" })] });      // L1 answers last
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText("Screen")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Make draft purchase order" }));
    await waitFor(() => expect(api.postOnce).toHaveBeenCalledWith("/inventory/reorder-list/draft-pos",
      { location_id: "L2", items: [{ part_id: "p2", qty: 3 }] }, expect.any(String)));
  });

  it("unticks a line that's already on an open draft, even with more to buy, and says which", async () => {
    mockList([row({ suggested_qty: 2, open_drafts: [{ id: "x", po_number: "PO-00012" }] })]);
    await openList();
    const box = await screen.findByLabelText("Order Screen") as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(box.disabled).toBe(true);
    expect(box.title).toBe("On draft PO-00012");
    expect((screen.getByRole("button", { name: "Make draft purchase order" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says there's nothing to buy when it's all on order", async () => {
    mockList([row({ suggested_qty: 0, on_order: 3 })]);
    await openList();
    const box = await screen.findByLabelText("Order Screen") as HTMLInputElement;
    expect(box.disabled).toBe(true);
    expect(box.title).toBe("Nothing to buy. It's already on order.");
  });
});
