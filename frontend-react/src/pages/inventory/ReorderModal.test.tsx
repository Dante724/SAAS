// F19: the reorder list and forecast need "Manage inventory". Without it the panel stays visible
// and its table says why in one row (owner rule: grey, don't hide), and nothing can be ordered from it.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const get = vi.fn();
vi.mock("../../api/client", async (orig) => {
  const real: any = await orig();
  return { ...real, api: { get: (...a: any[]) => get(...a), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() } };
});

import { ApiError } from "../../api/client";
import { NO_SUPPLIER_REASON, ReorderModal } from "./InventoryHub";

describe("reorder panel", () => {
  beforeEach(() => get.mockReset());

  it("shows the reason in the table when the role can't manage inventory (403)", async () => {
    get.mockImplementation((url: unknown) => String(url).includes("/inventory/reorder") ? Promise.reject(new ApiError(403, "Your role does not allow this action (can_manage_inventory)")) : Promise.resolve({ items: [] }));
    render(<ReorderModal onClose={() => {}} />);
    const note = await screen.findByTestId("reorder-denied");
    expect(note.textContent).toBe("Suggestions appear here once you have “Manage inventory”.");
    const btn = screen.getByRole("button", { name: /create draft pos/i }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.textContent).toBe("Create draft POs");   // no "(0)"
    expect(screen.queryByText(/Nothing is forecast to run out/)).toBeNull();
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
