// Settings › Industry › Asset tracking. Off: no screen asks for a customer's item or offers one, and a
// job that already has one still shows it. On: as always.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const shop = vi.hoisted(() => ({ on: false, server: null as boolean | null, may: true, refresh: 0 }));
vi.mock("../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, hasFeature: () => true, useMe: () => ({
    me: { id: "e1", name: "Sam", currency: "$", features: [], asset_tracking: shop.on }, loading: false, fmt: (n: number) => `$${n}`,
    can: (c?: string) => c !== "can_manage_settings" || shop.may, refresh: async () => { shop.refresh++; } }) };
});
vi.mock("../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./memberships/shared", async (orig) => ({ ...(await orig<any>()), MembershipsCard: () => null }));
vi.mock("../components/ScanButton", () => ({ default: () => <button type="button">Scan</button> }));
vi.mock("../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));

import RequirePermission from "../components/RequirePermission";
import NewJob from "../go/screens/NewJob";
import { AssetScreen } from "../go/screens/PartAsset";
import PublicCheckin from "../public/PublicCheckin";
import InventoryHub from "./inventory/InventoryHub";
import ClientDrawer from "./orders/ClientDrawer";
import CreateOrderDrawer from "./orders/CreateOrderDrawer";
import WODrawer from "./orders/WODrawer";
import WorkOrdersHub from "./orders/WorkOrdersHub";
import { AssetTrackingSwitch } from "./settings/SettingsHub";
import { InventoryPage } from "./settings/PricingInventory";
import { RoleEditor } from "./settings/TeamSettings";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "Content-Type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body), clone() { return this; } }) as unknown as Response;
const sys = (key: string) => ({ ref: `sys:${key}`, kind: "system", key, label: key, visible: true, required: false, require: "" });
const code = { ref: "cf:f1", kind: "custom", key: "device_passcode", label: "Device passcode", visible: true, required: false, require: "", of_item: true,
  field: { id: "f1", field_key: "device_passcode", field_label: "Device passcode", field_type: "text" } };
const extra = { ref: "cf:f2", kind: "custom", key: "accessories", label: "Accessories received", visible: true, required: false, require: "",
  field: { id: "f2", field_key: "accessories", field_label: "Accessories received", field_type: "text" } };
const mac = { id: "d1", brand: "Apple", model: "MacBook", serial: "SN1" };
let job: any, asked: string[], sent: { url: string; body: any }[];

beforeEach(() => {
  shop.on = false; shop.may = true; shop.refresh = 0; asked = []; sent = []; localStorage.clear();
  job = { id: "o1", order_number: "WO-1", status: "new", total: 0, lines: [], complaint: "Leaking tap", client: { id: "c1", name: "Ana" }, device: null };
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: /min-width/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    asked.push(url);
    if (init?.method && init.method !== "GET") { sent.push({ url, body: JSON.parse(String(init.body || "{}")) }); return reply({ id: "o9", order_number: "WO-9" }); }
    if (url.includes("/forms/types/t1/fields")) return reply({ items: [extra.field] });
    if (url.includes("/forms/types")) return reply({ items: [{ id: "t1", name: "Repair", is_default: true }] });
    // the server leaves the item itself out of the form while the switch is off
    if (url.includes("/forms/layout")) return reply({ items: [sys("client"), ...(shop.server ?? shop.on ? [sys("asset")] : [code, extra]), sys("complaint"), sys("priority")] });
    if (url.includes("/activity?")) return reply({ items: [], counts: { messages: 0, notes: 0, status: 0, payments: 0, files: 0 }, unread: 0, next_cursor: null, waiting: null,
      can: { note: true, message: true, see_messages: true }, customer: null });
    if (url.includes("/clients/c1/")) return reply({ id: "c1", name: "Ana", items: [], jobs: 0, warranties: [], past_jobs: [], can: {}, threads: [] });
    if (/\/orders\/o1$/.test(url)) return reply(job);
    if (url.includes("/orders?")) return reply({ items: [job], total: 1, status_counts: { new: 1 }, assignees: [], open_jobs: 1 });
    if (/\/clients\/c1$/.test(url)) return reply({ id: "c1", name: "Ana", balance: 0, order_count: 1, devices: [mac] });
    if (url.includes("/clients?")) return reply({ items: [{ id: "c1", name: "Ana", devices: [mac] }] });
    if (url.includes("/public/checkin/")) return reply({
      shop: { name: "Tap Co", logo: null, color: "#0f766e" }, location: { name: "Main" }, point: { name: "Door", kiosk: false }, mode: "walk_in", waiting: 0, wait_min: 0,
      form: { asset_label: null, groups: [], fields: [], reading: null, job_types: [], device_fields: [], terms: "Terms.", require_photo: false, welcome_text: "" } });
    return reply({ items: [], choices: [] });
  }));
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ({ beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, clearRect() {} })) as any;
});
afterEach(() => vi.unstubAllGlobals());

const show = (ui: React.ReactNode, at = "/") => { render(<MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter>); return userEvent.setup(); };
const LEFT = /\b(assets?|devices?|IMEI|VIN|serial)\b/i;
const nothingLeft = () => expect(document.body.textContent).not.toMatch(LEFT);

describe("asset tracking off", () => {
  it("the new job form has no item part and sends none", async () => {
    show(<CreateOrderDrawer onClose={() => {}} onCreated={() => {}} />);
    await screen.findByRole("heading", { name: "Job" });
    await waitFor(() => expect(asked.some((u) => u.includes("/forms/layout"))).toBe(true));
    expect(screen.queryByRole("heading", { name: /Asset/ })).toBeNull();
    nothingLeft();
    expect(asked.some((u) => u.includes("/assets"))).toBe(false);
    // the shop's own fields that sat with the item come after what was reported
    const own = await screen.findByLabelText(/Accessories received/);
    for (const main of ["What the customer reported", "Priority"]) expect(screen.getByLabelText(main).compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("an open job without an item says nothing about one; a job with one still shows it", async () => {
    const { unmount } = render(<MemoryRouter><WODrawer order={{ ...job }} onClose={() => {}} /></MemoryRouter>);
    await screen.findByText("Leaking tap");
    nothingLeft();
    unmount();
    job.device = mac;
    show(<WODrawer order={{ ...job }} onClose={() => {}} />);
    expect((await screen.findAllByText(/MacBook/)).length).toBeGreaterThan(0);
  });

  it("the work order list, the contact and the stock page drop theirs", async () => {
    const list = render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await screen.findAllByText("WO-1");
    expect(screen.queryByRole("columnheader", { name: /Asset|Device/ })).toBeNull();
    list.unmount();
    const contact = render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);
    await screen.findByRole("tab", { name: /^Work orders/ });
    expect(screen.queryByRole("tab", { name: /^Devices/ })).toBeNull();
    contact.unmount();
    show(<InventoryHub />, "/inventory");
    await waitFor(() => expect(asked.length).toBeGreaterThan(0));
    expect(screen.queryByText(/Devices & assets|Conversions/)).toBeNull();
    expect(asked.some((u) => /\/assets(\?|$)/.test(u))).toBe(false);
  });

  it("a link to the Assets page explains, with Settings only for those who may change it", () => {
    const { unmount } = render(<MemoryRouter><RequirePermission path="/assets"><p>the list</p></RequirePermission></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Asset tracking is off" })).toBeInTheDocument();
    expect(screen.queryByText("the list")).toBeNull();
    expect(screen.getByRole("link", { name: "Open Settings" })).toHaveAttribute("href", "/settings?section=industry");
    unmount(); shop.may = false;
    show(<RequirePermission path="/assets"><p>the list</p></RequirePermission>);
    expect(screen.queryByRole("link", { name: "Open Settings" })).toBeNull();
    expect(screen.getByRole("link", { name: "Go to Home" })).toBeInTheDocument();
  });

  it("the role editor leaves the item rights out and saves them as they were", async () => {
    const catalog = { Work: [{ code: "can_create_tickets", label: "Create work orders" }, { code: "can_view_asset_info", label: "View assets" }] };
    const role = { id: "r1", name: "Tech", perms_explicit: true, permissions: {}, effective: { can_create_tickets: true, can_view_asset_info: true } };
    const u = show(<RoleEditor role={role} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    expect(screen.queryByText("View assets")).toBeNull();
    expect(screen.getByText("Can do 1 of 1 things")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body.permissions.can_view_asset_info).toBe(true);
  });

  it("warehouse settings speak only of parts", async () => {
    show(<InventoryPage warehouses={[]} currency="$" onAdd={() => {}} onEdit={() => {}} onDelete={() => {}} />);
    await waitFor(() => expect(asked.length).toBeGreaterThan(0));
    expect(document.body.textContent).not.toMatch(/customers' items/i);
  });

  it("the phone app skips the item on a new job and on its page", async () => {
    const { unmount } = render(<MemoryRouter><NewJob /></MemoryRouter>);
    const u = userEvent.setup();
    await u.type(await screen.findByLabelText("Find a customer"), "Ana");
    await u.click(await screen.findByRole("button", { name: /^Ana/ }));
    nothingLeft();
    await u.click(screen.getAllByRole("button", { name: /^Create/ })[0]);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(Object.keys(sent[0].body).filter((k) => /device|asset/.test(k))).toEqual([]);
    unmount();
    show(<AssetScreen />);
    expect(screen.getByText("This page is switched off")).toBeInTheDocument();
  });

  it("self check-in asks only what's wrong and who they are", async () => {
    window.history.pushState({}, "", "/c/tok");
    render(<PublicCheckin token="tok" />);
    await screen.findByText("Your details");
    expect(screen.queryByRole("heading", { name: /^Your (?!details)/ })).toBeNull();
    nothingLeft();
  });
});

describe("the switch", () => {
  it("saves, then has the app read the shop again", async () => {
    const u = show(<AssetTrackingSwitch />);
    expect(screen.getByRole("switch", { name: "Asset tracking" })).not.toBeChecked();
    await u.click(screen.getByRole("switch", { name: "Asset tracking" }));
    await waitFor(() => expect(shop.refresh).toBe(1));
    expect(sent[0]).toMatchObject({ url: "/api/staff/company", body: { enable_asset_tracking: true } });
  });

  it("isn't there for a role that can't change settings", () => {
    shop.may = false;
    show(<AssetTrackingSwitch />);
    expect(screen.queryByRole("switch")).toBeNull();
  });
});

describe("asset tracking on", () => {
  it("the form, the contact and the Assets page are as always", async () => {
    shop.on = true;
    const form = render(<MemoryRouter><CreateOrderDrawer onClose={() => {}} onCreated={() => {}} /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: /Asset/ })).toBeInTheDocument();
    form.unmount();
    const contact = render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);
    expect(await screen.findByRole("tab", { name: /^Devices/ })).toBeInTheDocument();
    contact.unmount();
    show(<RequirePermission path="/assets"><p>the list</p></RequirePermission>);
    expect(screen.getByText("the list")).toBeInTheDocument();
  });
});

describe("a screen opened before the switch was flipped", () => {
  afterEach(() => { shop.server = null; });
  it.each([["the job form", <CreateOrderDrawer onClose={() => {}} onCreated={() => {}} />], ["the phone app", <NewJob />]])("%s reads the shop again, and only then", async (_name, ui) => {
    shop.on = true; shop.server = false; shop.refresh = 0;
    show(ui);
    await waitFor(() => expect(shop.refresh).toBe(1));
    cleanup();
    shop.server = true; shop.refresh = 0; asked = [];
    show(ui);
    await waitFor(() => expect(asked.some((u) => u.includes("/forms/layout"))).toBe(true));
    await new Promise((r) => setTimeout(r, 30));
    expect(shop.refresh).toBe(0);
  });
});
