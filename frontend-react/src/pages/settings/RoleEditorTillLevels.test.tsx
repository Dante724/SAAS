// PR C2: the till's three-way rights in the roles editor. "Give discounts" and "Change prices" are
// Yes / Needs approval / No inside the existing Sales group (each a pair of codes on the server),
// with "Max discount %" beside them. The *_no_approval codes never show as raw switches.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import { RoleEditor } from "./TeamSettings";

let bodies: any[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  bodies = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PUT" || init?.method === "POST") { bodies.push(JSON.parse(String(init.body))); return reply({}); }
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

// The catalog as GET /settings/rbac/catalog sends it: "Give discounts" lives in General today.
const catalog = {
  General: [{ code: "can_set_discount", label: "Give discounts (jobs, the till, coupons)" }, { code: "can_see_profit", label: "See estimated profit" }],
  Sales: [
    { code: "can_create_sales", label: "Create sales" },
    { code: "can_edit_sale_price", label: "Change prices at the till" },
    { code: "can_edit_sale_price_no_approval", label: "Change prices without a manager's PIN" },
    { code: "can_discount_no_approval", label: "Give discounts without a manager's PIN (up to the max discount)" },
  ],
};
const levels = {
  sale_discount: { codes: ["can_set_discount", "can_discount_no_approval"], group: "Sales", label: "Give discounts" },
  sale_price: { codes: ["can_edit_sale_price", "can_edit_sale_price_no_approval"], group: "Sales", label: "Change prices" },
};
const limits = { max_discount_pct: { group: "Sales", label: "Max discount %", min: 0, max: 100 } };

const cashier = { id: "r1", name: "Cashier", perms_explicit: true, max_discount_pct: 25,
  permissions: { can_create_sales: true, can_set_discount: true, can_discount_no_approval: true, can_edit_sale_price: true, can_edit_sale_price_no_approval: false } };

function open(role: any = cashier) {
  const saved = vi.fn();
  render(<RoleEditor role={role} catalog={catalog} levels={levels} limits={limits} statuses={[]} onClose={() => {}} onSaved={saved} />);
  return saved;
}
const sales = () => screen.getByRole("group", { name: "Sales" });

describe("Role editor: till rights", () => {
  it("shows Give discounts and Change prices as Yes / Needs approval / No in Sales, with Max discount %", async () => {
    const u = userEvent.setup();
    open();
    await u.click(screen.getByRole("button", { name: /^Sales/ }));
    const g = sales();
    const discounts = within(g).getByRole("group", { name: "Give discounts" });
    expect(within(discounts).getAllByRole("button").map((b) => b.textContent)).toEqual(["Yes", "Needs approval", "No"]);
    expect(within(discounts).getByRole("button", { name: "Yes" })).toHaveAttribute("aria-pressed", "true");
    const prices = within(g).getByRole("group", { name: "Change prices" });
    expect(within(prices).getByRole("button", { name: "Needs approval" })).toHaveAttribute("aria-pressed", "true");
    expect(within(g).getByLabelText("Max discount %")).toHaveValue(25);
    // the pair's second code is never a raw switch, and "Give discounts" isn't also in General
    expect(screen.queryByRole("switch", { name: /without a manager's PIN/ })).toBeNull();
    expect(screen.queryByRole("switch", { name: /Give discounts/ })).toBeNull();
    expect(screen.queryByRole("switch", { name: /Change prices/ })).toBeNull();
  });

  it("maps each choice onto the two codes and saves the max % (empty = the shop default)", async () => {
    const u = userEvent.setup();
    const saved = open();
    await u.click(screen.getByRole("button", { name: /^Sales/ }));
    const g = sales();
    await u.click(within(within(g).getByRole("group", { name: "Give discounts" })).getByRole("button", { name: "Needs approval" }));
    await u.click(within(within(g).getByRole("group", { name: "Change prices" })).getByRole("button", { name: "No" }));
    fireEvent.change(within(g).getByLabelText("Max discount %"), { target: { value: "" } });
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(saved).toHaveBeenCalled());
    expect(bodies[0].permissions).toMatchObject({ can_set_discount: true, can_discount_no_approval: false, can_edit_sale_price: false, can_edit_sale_price_no_approval: false });
    expect(bodies[0].max_discount_pct).toBeNull();
  });

  it("Yes turns both codes on and a typed max % is sent as a number", async () => {
    const u = userEvent.setup();
    const saved = open({ ...cashier, max_discount_pct: null, permissions: { ...cashier.permissions, can_discount_no_approval: false } });
    await u.click(screen.getByRole("button", { name: /^Sales/ }));
    const g = sales();
    expect(within(g).getByLabelText("Max discount %")).toHaveValue(null);
    expect(within(g).getByLabelText("Max discount %")).toHaveAttribute("placeholder", "Shop default");
    await u.click(within(within(g).getByRole("group", { name: "Give discounts" })).getByRole("button", { name: "Yes" }));
    await u.type(within(g).getByLabelText("Max discount %"), "15");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(saved).toHaveBeenCalled());
    expect(bodies[0].permissions).toMatchObject({ can_set_discount: true, can_discount_no_approval: true });
    expect(bodies[0].max_discount_pct).toBe(15);
  });

  it("the max % is greyed, not hidden, when discounts are No", async () => {
    const u = userEvent.setup();
    open();
    await u.click(screen.getByRole("button", { name: /^Sales/ }));
    const g = sales();
    await u.click(within(within(g).getByRole("group", { name: "Give discounts" })).getByRole("button", { name: "No" }));
    expect(within(g).getByLabelText("Max discount %")).toBeDisabled();
  });

  it("keeps the max % a role already has when the server's catalog has no levels (older server)", async () => {
    const u = userEvent.setup();
    const saved = vi.fn();
    render(<RoleEditor role={cashier} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={saved} />);
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(saved).toHaveBeenCalled());
    expect(bodies[0].max_discount_pct).toBe(25);
  });
});
