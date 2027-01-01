// The items on an open job: "Print labels" and "Add item" (a new one with a number, as on the new job
// form), and a bench sticker for each item that carries the item's own code beside the job's.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const role = vi.hoisted(() => ({ no: [] as string[] }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ can: (p: string) => !role.no.includes(p), me: { org_name: "Shop" } }) }));
const printed: string[] = [];
vi.mock("../../lib/safeHtml", async (orig) => ({ ...(await orig<any>()), printHtmlInFrame: (h: string) => { printed.push(h); } }));
const asked = vi.hoisted(() => vi.fn(async () => false));
vi.mock("../../lib/dialog", async (orig) => ({ ...(await orig<any>()), confirmDialog: asked }));
import WODrawer from "./WODrawer";
import { resetTerminology } from "../../lib/useTerminology";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const order: any = { id: "o1", order_number: "WO-12", status: "new", client: { id: "c1", name: "Dana" }, lines: [], total: 0, complaint: "" };
const item = (n: number) => ({ id: `i${n}`, asset_id: `a${n}`, asset: { id: `a${n}`, brand: "Phone", model: String(n), serial: `PHO-${n}` }, outcome: "open", line_count: 0, total: 0, is_primary: n === 1, complaint: null });
let wording: Promise<unknown> | null = null, auto: Record<string, any> = {}, posts: [string, any][] = [], refuse = false, noLabels = false, lost = false, keys: (string | null)[] = [];
beforeEach(() => {
  printed.length = 0; auto = {}; wording = null; resetTerminology(); posts = []; role.no = []; refuse = noLabels = lost = false; keys = []; asked.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/items/labels")) return noLabels ? reply({ detail: "no" }, 403) : reply({ css: "", items: [1, 2].map((n) => ({ id: `i${n}`, name: `Phone ${n}`, number: `PHO-${n}`, qr: "", bar: "", code: `<svg data-item='${n}'></svg>` })) });
    if (url.endsWith("/orders/o1/items") && init?.method === "POST") { keys.push(new Headers(init.headers).get("Idempotency-Key")); if (lost) throw new TypeError("Failed to fetch"); posts.push([url, JSON.parse(String(init.body))]); return refuse ? reply({ detail: { message: "That number is taken." } }, 409) : reply({ items: [item(1), item(2), item(3)] }, 201); }
    if (url.endsWith("/orders/o1/items")) return reply({ enabled: true, items: [item(1), item(2)] });
    if (url.includes("/order-barcode/")) return reply({ code: "9", svg: "<svg data-job='1'></svg>" });
    if (url.includes("/forms/layout")) return reply({ detail: "no" }, 403);     // the form then shows every built-in field
    if (url.includes("/settings/industry-template") && wording) return reply(await wording);
    if (url.includes("/forms/autofill?entity=device")) return reply({ values: auto });
    if (url.includes("/generate-serial")) return reply({ serial: "PHO-3" });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = async () => { render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>); await screen.findByText("Items on this job"); return userEvent.setup(); };

describe("items on an open job", () => {
  it("each sticker has its own item's code and the job's", async () => {
    const u = await show();
    await u.click(screen.getAllByRole("button", { name: "Print sticker" })[0]);
    await waitFor(() => expect(printed).toHaveLength(1));
    const [, one, two] = printed[0].split('<div class="s">');
    expect(one).toContain("data-item='1'"); expect(one).not.toContain("data-item='2'"); expect(one).toContain("data-job");
    expect(two).toContain("data-item='2'"); expect(two).not.toContain("data-item='1'"); expect(two).toContain("data-job");
  });
  it("still prints with the job's code when the items' can't be read", async () => {
    noLabels = true; const u = await show();
    await u.click(screen.getAllByRole("button", { name: "Print sticker" })[0]);
    await waitFor(() => expect(printed).toHaveLength(1));
    expect(printed[0].match(/data-job/g)).toHaveLength(2);
  });
  it("adds a new item with a number Teckli gives", async () => {
    const u = await show();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await u.click(screen.getByRole("button", { name: "Add item" }));
    expect(screen.getByRole("alert")).toHaveTextContent("or tap Generate if it has none");
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(document.getElementById("item-number")).toHaveValue("PHO-3"));
    await u.type(screen.getByLabelText("Model"), "3310"); await u.type(screen.getByLabelText("What's wrong with it"), "Keys");
    refuse = true; await u.click(screen.getByRole("button", { name: "Add item" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("That number is taken."));
    refuse = false; await u.click(screen.getByRole("button", { name: "Add item" }));
    expect(await screen.findByText("Phone 3")).toBeInTheDocument();
    expect(posts[1][1]).toMatchObject({ asset_generate: true, asset_serial: "PHO-3", asset_model: "3310", complaint: "Keys" });
  });
  it("what the shop's rules fill in goes with the item, though the full form was never opened", async () => {
    auto = { carrier: "Unlocked" }; const u = await show();
    await u.click(screen.getByRole("button", { name: "Add item" })); await new Promise((r) => setTimeout(r, 20));
    await u.click(screen.getByRole("button", { name: "Cancel" })); await u.click(screen.getByRole("button", { name: "Add item" }));      // only filled in: not half typed
    await u.click(screen.getByRole("button", { name: "Generate" })); await waitFor(() => expect(document.getElementById("item-number")).toHaveValue("PHO-3"));
    expect(screen.queryByText("Unlocked")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await waitFor(() => expect(posts).toHaveLength(1)); expect(posts[0][1]).toMatchObject({ asset_serial: "PHO-3", asset_custom_data: { carrier: "Unlocked" } });
  });
  it("a number typed before the shop's wording arrives stays in the box", async () => {
    let come!: (v: unknown) => void; wording = new Promise((r) => { come = r; }); const u = await show();
    await u.click(screen.getByRole("button", { name: "Add item" })); await u.type(document.getElementById("item-number")!, "3524");
    come({ current: "phone", describe: { asset_label: "Device", groups: [{ key: "p", label: "Phone", identifier: { primary: "imei", allowed: ["imei", "serial"] } }] } });
    await screen.findByLabelText(/^IMEI/); await waitFor(() => expect(document.getElementById("item-number")).toHaveValue("3524"));
    await u.click(screen.getByRole("button", { name: "Add item" })); await waitFor(() => expect(posts[0][1]).toMatchObject({ asset_imei: "3524", asset_serial: null }));
    resetTerminology();
  });
  it("details left in the full form are saved with the item", async () => {
    const u = await show(), p = () => within(screen.getByRole("dialog", { name: "Asset details" }));
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await u.click(screen.getByRole("button", { name: "Generate" })); await waitFor(() => expect(document.getElementById("item-number")).toHaveValue("PHO-3"));
    await u.click(screen.getByRole("button", { name: "More details" })); await u.type(p().getByLabelText("Color"), "Blue"); await u.click(p().getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Also saved: Color")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await waitFor(() => expect(posts[0][1]).toMatchObject({ asset_color: "Blue" }));
  });
  it("the + opens the whole item form, and its details go with the item", async () => {
    const u = await show();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await u.type(screen.getByLabelText("Model"), "3310");
    await u.click(screen.getByRole("button", { name: "Open the full asset form" }));
    const p = within(screen.getByRole("dialog", { name: "Asset details" }));
    expect(p.getByText("For Dana")).toBeInTheDocument(); expect(p.getByLabelText("Model")).toHaveValue("3310");
    await u.click(p.getByRole("button", { name: "Generate" })); await waitFor(() => expect(p.getByLabelText(/^Serial number/)).toHaveValue("PHO-3"));
    await u.type(p.getByLabelText("Color"), "Blue"); await u.selectOptions(p.getByLabelText("Condition"), "Good");
    await u.click(p.getByRole("button", { name: "Add asset" }));
    expect(posts).toHaveLength(0);                                // the panel sends nothing itself
    expect(document.getElementById("item-number")).toHaveValue("PHO-3"); expect(screen.getByText("Good, Blue")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0][1]).toMatchObject({ asset_serial: "PHO-3", asset_generate: true, asset_model: "3310", asset_color: "Blue", asset_condition: "Good" });
  });
  it("adds one by name only", async () => {
    const u = await show();
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await u.click(screen.getByRole("button", { name: "Add it by name only" }));
    await u.type(screen.getByLabelText("What it is"), "Charger");
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await waitFor(() => expect(posts[0][1]).toEqual({ label: "Charger", complaint: null }));
  });
  it("a role sees only what it may do", async () => {
    role.no = ["can_create_tickets"]; await show();
    expect(screen.queryByRole("button", { name: "Add item" })).toBeNull();
    expect(screen.getByRole("button", { name: "Print labels" })).toBeInTheDocument();
  });
  it("a role that can't look items up isn't offered labels", async () => {
    role.no = ["can_create_tickets", "can_view_asset_info"]; await show();
    expect(screen.queryByRole("button", { name: "Print labels" })).toBeNull();
  });
  it("a retry after a lost answer goes under the same key, the next item under its own", async () => {
    const u = await show();
    const add = async () => { await u.click(screen.getByRole("button", { name: "Add item" })); };
    await add(); await u.click(screen.getByRole("button", { name: "Add it by name only" }));
    await u.type(screen.getByLabelText("What it is"), "Charger");
    lost = true; await add(); expect(await screen.findByRole("alert")).toHaveTextContent("No connection");
    lost = false; await add(); await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() => expect(screen.queryByLabelText("What it is")).toBeNull());
    await add(); await u.click(screen.getByRole("button", { name: "Add it by name only" }));
    await u.type(screen.getByLabelText("What it is"), "Charger"); await add();
    await waitFor(() => expect(keys).toHaveLength(3));
    expect(keys[0]).toBeTruthy(); expect(keys[1]).toBe(keys[0]); expect(keys[2]).not.toBe(keys[0]);
  });
  it("closing with an item half filled in asks first, and another tab keeps it", async () => {
    const close = vi.fn(); render(<MemoryRouter><WODrawer order={order} onClose={close} /></MemoryRouter>); const u = userEvent.setup();
    await screen.findByText("Items on this job");
    await u.click(screen.getByRole("button", { name: "Add item" }));
    await u.type(screen.getByLabelText("Model"), "3310");
    await u.click(screen.getByRole("tab", { name: /Checklists/ })); await u.click(screen.getByRole("tab", { name: /Details/ }));
    expect(await screen.findByLabelText("Model")).toHaveValue("3310");
    await u.keyboard("{Escape}");
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(close).not.toHaveBeenCalled();
  });
  it("Escape in Print labels closes only that window", async () => {
    const close = vi.fn(); render(<MemoryRouter><WODrawer order={order} onClose={close} /></MemoryRouter>); const u = userEvent.setup();
    await screen.findByText("Items on this job");
    await u.click(screen.getByRole("button", { name: "Print labels" }));
    await screen.findByRole("dialog", { name: "Print labels" });
    await u.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Print labels" })).toBeNull());
    expect(close).not.toHaveBeenCalled();
  });
});
