// The bar over Stock: what Customize changes, who may change what, the eye over the amounts, and no bar at all.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { put, type Bar } from "./bar";

const perms = { deny: new Set<string>(), who: "u1" };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: { id: perms.who }, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import InventoryHub from "./InventoryHub";

const OWNER: Bar = { show: true, places: ["low", "open", "worth"], covered: false, allowed: ["low", "open", "late", "worth", "idle", "held"], staff_off: [] };
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let bar: Bar, sent: { url: string; method: string; body: any }[] = [], urls: string[] = [], broken = "";
beforeEach(() => {
  bar = { ...OWNER }; sent = []; urls = []; broken = ""; perms.deny = new Set(); perms.who = "u1"; localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u), method = init?.method || "GET"; urls.push(url);
    if (method !== "GET") {
      const body = JSON.parse(String(init?.body || "{}"));
      if (broken && url.includes(broken)) return reply({ detail: "No connection" }, 500);
      sent.push({ url, method, body });
      bar = url.includes("/inventory/bar") ? { ...bar, staff_off: [...bar.staff_off!.filter((f) => !(f in body.staff)), ...Object.keys(body.staff).filter((f) => !body.staff[f])] as Bar["staff_off"] } : { ...bar, ...body };
      return reply({ ok: true });
    }
    const has = (f: any) => bar.show && bar.places.includes(f);
    if (url.includes("/inventory/summary")) return reply({
      low: has("low") ? 3 : null, out: has("low") ? 1 : null, orders: { open: 2, late: 1, draft: 0 }, worth: has("worth") ? { value: 900, products: 2 } : null,
      idle: has("idle") ? { value: 450, products: 4 } : null, held: has("held") ? 5 : null, bar });
    if (url.includes("/staff/inventory-settings")) return reply({ enable_reservations: true });
    if (/\/catalog\/products(\?|$)/.test(url)) return reply({ items: [{ id: "p2", name: "Battery", qty_available: 9, sell_price: 5, stock_value: 77 }], total: 1 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const hub = async () => { const r = render(<MemoryRouter initialEntries={["/inventory"]}><InventoryHub /></MemoryRouter>); await screen.findByText("Battery"); return r; };
const strip = () => screen.queryByRole("group", { name: "Stock at a glance" });
const names = () => [...strip()!.querySelectorAll("button[type=button]")].filter((b) => !b.getAttribute("aria-label")).map((b) => b.querySelector("span")!.textContent);
const open = async () => { await userEvent.click(await screen.findByRole("button", { name: "Customize the bar" })); return screen.findByRole("dialog", { name: "Customize the bar" }); };
const save = (d: HTMLElement) => userEvent.click(within(d).getByRole("button", { name: "Save" }));

describe("the bar over Stock", () => {
  it("puts other figures in the places, and each opens its own list", async () => {
    await hub();
    const d = await open();
    await userEvent.selectOptions(within(d).getByRole("combobox", { name: "Left" }), "idle");
    await userEvent.selectOptions(within(d).getByRole("combobox", { name: "Right" }), "held");
    await save(d);
    await waitFor(() => expect(names()).toEqual(["Not sold in 90 days", "On its way", "Reserved for jobs"]));
    expect(sent).toEqual([expect.objectContaining({ method: "PATCH", body: { places: ["idle", "open", "held"] } })]);
    await userEvent.click(screen.getByRole("button", { name: /^Not sold in 90 days/ }));
    await waitFor(() => expect(urls.some((u) => u.includes("side=idle") && u.includes("sort=stock_value"))).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: /^Reserved for jobs/ }));
    await waitFor(() => expect(urls.some((u) => u.includes("side=held") && u.includes("sort=qty_reserved"))).toBe(true));
  });
  it("switches off entirely, leaves nothing behind, and comes back from the bookmark button", async () => {
    await hub();
    let d = await open();
    await userEvent.click(within(d).getByRole("switch", { name: "Show the bar" }));
    await save(d);
    await waitFor(() => expect(strip()).toBeNull());
    await userEvent.click(screen.getByRole("button", { name: "Saved views" }));
    d = await open();
    await userEvent.click(within(d).getByRole("button", { name: "Back to the default" }));
    await save(d);
    await waitFor(() => expect(names()).toEqual(["Running out", "On its way", "Stock worth"]));
  });
  it("is drawn right from the start the next time, before the server answers", async () => {
    bar.show = false;
    const first = await hub(); await waitFor(() => expect(strip()).toBeNull()); first.unmount();
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((u: string, i?: RequestInit) => (String(u).includes("/summary") ? new Promise(() => {}) : real(u, i))));
    const again = await hub();
    expect(strip()).toBeNull();
    again.unmount(); perms.who = "u2";          // the next person on this computer starts from their own
    await hub();
    expect(names()).toEqual(["Running out", "On its way", "Stock worth"]);
  });
  it("lets only those who may change shop settings choose what staff can see", async () => {
    const owners = await hub();
    let d = await open();
    await userEvent.click(within(d).getByRole("switch", { name: "Staff can see Stock worth" }));
    await save(d);
    await waitFor(() => expect(sent).toEqual([expect.objectContaining({ method: "PUT", body: { staff: { worth: false } } })]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    bar = { ...OWNER, staff_off: null, allowed: ["low", "idle", "held"], places: ["low", null, null] };
    perms.deny = new Set(["can_view_purchase_price", "can_manage_inventory", "can_create_purchase_orders", "can_approve_purchase_orders"]);
    owners.unmount();
    await hub();
    await waitFor(() => expect(names()).toEqual(["Running out"]));
    d = await open();
    expect(within(d).queryByText("What staff can see")).toBeNull();
    expect(within(d).queryByRole("option", { name: "Stock worth" })).toBeNull();
  });
  it("covers the amounts with the eye, in the list too, and remembers it", async () => {
    await hub();
    await userEvent.click(await screen.findByRole("button", { name: /^Stock worth/ }));
    await screen.findByRole("columnheader", { name: /Worth/ });
    await userEvent.click(screen.getByRole("button", { name: "Cover the amount" }));
    expect(screen.getByRole("button", { name: /^Stock worth/ })).toHaveTextContent("••••");
    expect(screen.getByRole("button", { name: /^Stock worth/ })).not.toHaveTextContent("900");
    expect(screen.queryByText(/77/)).toBeNull();
    await waitFor(() => expect(sent).toEqual([expect.objectContaining({ body: { covered: true } })]));
    await userEvent.click(screen.getByRole("button", { name: "Show the amount" }));
    expect(screen.getByRole("button", { name: /^Stock worth/ })).toHaveTextContent("900");
  });
  it("says so when a change didn't save, and keeps what was typed", async () => {
    broken = "/inventory/bar";
    await hub();
    const d = await open();
    await userEvent.selectOptions(within(d).getByRole("combobox", { name: "Right" }), "");
    await userEvent.click(within(d).getByRole("switch", { name: "Staff can see Stock worth" }));
    await save(d);
    expect(await within(d).findByRole("alert")).toHaveTextContent("Your bar is saved, but what staff can see isn't.");
    broken = "/prefs/";
    await save(d);
    await waitFor(() => expect(within(d).getByRole("alert")).toHaveTextContent("Your changes didn't save."));
    expect(within(d).getByRole("switch", { name: "Staff can see Stock worth" })).toHaveAttribute("aria-checked", "false");
  });
  it("ends the list's filter when its figure leaves the bar", async () => {
    await hub();
    await userEvent.click(await screen.findByRole("button", { name: /^Stock worth/ }));
    await screen.findByRole("columnheader", { name: /Worth/ });
    const d = await open();
    await userEvent.selectOptions(within(d).getByRole("combobox", { name: "Right" }), "");
    await save(d);
    await waitFor(() => expect(screen.queryByRole("columnheader", { name: /Worth/ })).toBeNull());
  });
  it("swaps two figures instead of showing one twice", () => {
    expect(put(["low", "open", "worth"], 0, "worth")).toEqual(["worth", "open", "low"]);
    expect(put(["low", "open", "worth"], 2, null)).toEqual(["low", "open", null]);
    expect(put(["low", null, null], 1, "low")).toEqual([null, "low", null]);
  });
});
