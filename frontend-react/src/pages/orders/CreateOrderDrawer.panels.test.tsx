// The full customer and item forms over a new job: they start with what the short fields have, give back
// what was filled in. Cancel changes nothing on the job, and what was typed is there the next time.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const shop = vi.hoisted(() => ({ several: true, assets: true }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => true, me: { several_items: shop.several } }), hasFeature: () => false }));
vi.mock("../../hooks/useAssets", () => ({ useAssets: () => shop.assets, useAssetsCheck: () => () => {} }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));
vi.mock("../../lib/itemSticker", () => ({ autoPrintSticker: async () => true, autoPrintLabels: async () => 1 }));
import CreateOrderDrawer from "./CreateOrderDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ANA = { id: "c1", name: "Ana Ruiz" };
const OLD = { id: "d1", brand: "Nokia", model: "3310", serial: "N-1", client: ANA, owner_type: "client", same_client: true, exact: true, jobs: 1, recent_jobs: [] };
const sys = (key: string, label: string, required = false) => ({ ref: `sys:${key}`, kind: "system", key, label, visible: true, required });
const CARRIER = { id: "f1", field_key: "carrier", field_label: "Carrier", field_type: "text", required: false };
let clientForm: any[], bodies: any[], people: any[], device: any[], given: number, hold: Promise<void> | null;
beforeEach(() => {
  shop.several = shop.assets = true; bodies = []; people = []; given = 0; hold = null; clientForm = [sys("phone", "Phone"), sys("email", "Email"), sys("notes", "Notes"), sys("source", "Lead source")];
  device = [sys("identifiers", "Serial"), sys("asset_type", "Type"), sys("brand", "Brand"), sys("model", "Model"), sys("condition", "Condition"), sys("color", "Color"), { ref: "cf:f1", kind: "custom", key: "carrier", label: "Carrier", visible: true, required: false, field: CARRIER }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const post = init?.method === "POST" ? JSON.parse(String(init.body || "{}")) : null;
    if (post && url === "/api/orders") { bodies.push(post); return reply({ id: "o1", order_number: "WO-1" }); }
    if (post && url === "/api/clients") { people.push(post); return reply({ id: "n1", name: post.name }, 201); }
    if (url === "/api/assets/generate-serial") { const n = ++given; if (hold) await hold; return reply({ serial: `PHO-${n}` }); }
    if (url.startsWith("/api/assets/lookup")) return reply({ items: url.includes("q=N-1") ? [OLD] : [], more: false });
    if (url === "/api/forms/layout?form=device") return reply({ items: device });
    if (url === "/api/forms/layout?form=client") return reply({ items: clientForm });
    if (url.startsWith("/api/forms/entity-fields?entity=device")) return reply({ items: [CARRIER] });
    if (url.startsWith("/api/forms/autofill?entity=device")) return reply({ values: { carrier: "Unlocked" } });
    if (url.startsWith("/api/clients/by-phone")) return reply({ match: null, in_use: false });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const start = (client: typeof ANA | null = ANA) => { const u = userEvent.setup(), onClose = vi.fn(); render(<MemoryRouter><CreateOrderDrawer prefillClient={client} onClose={onClose} onCreated={() => {}} /></MemoryRouter>); return { u, onClose }; };
const box = () => document.getElementById("item-number") as HTMLInputElement;
const plus = () => screen.getByRole("button", { name: "Open the full asset form" });
const panel = () => within(screen.getByRole("dialog", { name: "Asset details" }));
const save = (u: ReturnType<typeof userEvent.setup>) => u.click(screen.getByRole("button", { name: "Save and create another" }));

describe("the full item form", () => {
  it("starts with the short fields, gives everything back, and is saved with the job", async () => {
    const { u } = start(null);
    await u.type(screen.getByLabelText("Brand"), "Nokia");
    await u.click(plus());                                                // before anyone is chosen
    let p = panel();
    expect(p.getByLabelText("Brand")).toHaveValue("Nokia"); expect(p.queryByText(/^For (?!parts)/)).toBeNull();
    await u.click(p.getByRole("button", { name: "Add asset" }));
    expect(p.getByRole("alert")).toHaveTextContent("tap Generate if it has none");
    await u.click(p.getByRole("button", { name: "Generate" })); await waitFor(() => expect(p.getByLabelText(/^Serial number/)).toHaveValue("PHO-1"));
    await u.type(p.getByLabelText("Color"), "Blue");
    expect(await p.findByLabelText("Carrier")).toHaveValue("Unlocked");
    await u.clear(p.getByLabelText("Carrier")); await u.type(p.getByLabelText("Carrier"), "Vi");
    await u.type(p.getByLabelText("Device passcode"), "2580");
    await u.click(p.getByRole("button", { name: "Add asset" }));
    expect(box()).toHaveValue("PHO-1"); expect(screen.getByLabelText("Device passcode")).toHaveValue("2580");
    expect(screen.getByText("Blue, Vi")).toBeInTheDocument();
    expect(plus()).toHaveFocus();
    await u.click(screen.getByRole("button", { name: "More details" }));
    p = panel(); expect(p.getByRole("button", { name: "Save" })).toBeInTheDocument(); expect(p.getByLabelText("Color")).toHaveValue("Blue");
    await u.keyboard("{Escape}");
    await u.click(screen.getByRole("button", { name: "Customer" }));       // someone new, in the short fields, with it
    await u.type(screen.getByLabelText(/^Name/), "Ro"); await u.type(screen.getByLabelText(/^Phone/), "5550199");
    await save(u); await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ new_client: { name: "Ro", phone: "5550199", email: null }, asset_brand: "Nokia", asset_serial: "PHO-1", asset_generate: true, asset_color: "Blue", asset_custom_data: { carrier: "Vi" }, device_passcode: "2580" });
    expect(bodies[0]).not.toHaveProperty("more_items"); expect(people).toHaveLength(0);
  });
  it("Cancel and Escape change nothing and leave the job open", async () => {
    const { u, onClose } = start();
    for (const leave of [() => u.click(panel().getByRole("button", { name: "Cancel" })), () => u.keyboard("{Escape}")]) {
      await u.click(screen.getByRole("button", { name: "More details" }));
      expect(panel().getByText("For Ana Ruiz")).toBeInTheDocument();
      await u.type(panel().getByLabelText("Model"), "X9"); await leave();
      expect(screen.queryByRole("dialog", { name: "Asset details" })).toBeNull();
      expect(screen.getByLabelText("Model")).toHaveValue("");
      expect(screen.getByRole("button", { name: "More details" })).toHaveFocus();
    }
    expect(onClose).not.toHaveBeenCalled();
  });
  it("Cancel keeps what was typed: named, there again on More details, and never dropped by saving the job", async () => {
    const { u } = start(); await u.type(box(), "S-5"); await u.tab();
    await u.click(screen.getByRole("button", { name: "More details" }));
    await waitFor(() => expect(panel().getByLabelText("Carrier")).toHaveValue("Unlocked"));
    await u.type(panel().getByLabelText("Color"), "Blue"); await u.type(panel().getByLabelText("Model"), "X9");
    await u.clear(panel().getByLabelText("Carrier")); await u.type(panel().getByLabelText("Carrier"), "Vi"); await u.keyboard("{Escape}");
    expect(screen.getByText("Not saved yet: Model, Color, Carrier")).toBeInTheDocument();
    await save(u); expect(bodies).toHaveLength(0);
    expect(screen.getByRole("alert")).toHaveTextContent("Model, Color, Carrier are not saved yet. Open More details to add them, or discard.");
    await waitFor(() => expect(screen.getByRole("button", { name: "More details" })).toHaveFocus());
    await u.type(screen.getByLabelText("Model"), "X10");                                  // typed since, on the short form: it wins
    expect(screen.getByText("Not saved yet: Color, Carrier")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "More details" }));
    expect(panel().getByLabelText("Color")).toHaveValue("Blue"); expect(panel().getByLabelText("Model")).toHaveValue("X10"); expect(await panel().findByLabelText("Carrier")).toHaveValue("Vi");
    await u.click(panel().getByRole("button", { name: "Add asset" }));
    expect(screen.queryByText(/Not saved yet/)).toBeNull();
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ asset_color: "Blue", asset_model: "X10", asset_custom_data: { carrier: "Vi" } }));
  });
  it("Discard lets the job go without it, and opening and closing the form keeps nothing", async () => {
    const { u } = start(); await u.type(box(), "S-5"); await u.tab();
    await u.click(plus()); await panel().findByLabelText("Carrier"); await u.click(panel().getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText(/Not saved yet/)).toBeNull();
    await u.click(plus()); await u.type(panel().getByLabelText("Color"), "Blue"); await u.click(panel().getByRole("button", { name: "Cancel" }));
    await u.click(screen.getByRole("button", { name: "Discard" }));
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ asset_serial: "S-5", asset_color: null, asset_custom_data: { carrier: "Unlocked" } }));
  });
  it("an item with only unsaved details is not left out when another is opened", async () => {
    const { u } = start(); await u.type(box(), "S-1"); await u.tab(); await u.click(screen.getByRole("button", { name: /^Another/ }));
    await u.click(plus()); await u.type(panel().getByLabelText("Color"), "Blue"); await u.click(panel().getByRole("button", { name: "Cancel" }));
    await save(u); expect(bodies).toHaveLength(0); expect(screen.getByRole("alert")).toHaveTextContent("Color is not saved yet");
  });
  it("a number that arrives after the panel closed goes nowhere", async () => {
    let go!: () => void; hold = new Promise<void>((r) => { go = r; });
    const { u } = start(); await u.click(plus());
    await u.click(panel().getByRole("button", { name: "Generate" })); await u.click(panel().getByRole("button", { name: "Cancel" }));
    go(); await new Promise((r) => setTimeout(r, 30));
    expect(box()).toHaveValue("");
  });
  it("a number asked for in the short form doesn't replace what the panel filled in since", async () => {
    let go!: () => void; hold = new Promise<void>((r) => { go = r; });
    const { u } = start(); await u.click(screen.getByRole("button", { name: "Generate" })); await u.click(plus());
    await u.type(panel().getByLabelText(/^Serial number/), "S-9"); await u.click(panel().getByRole("button", { name: "Add asset" }));
    go(); await new Promise((r) => setTimeout(r, 30));
    expect(box()).toHaveValue("S-9");
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ asset_serial: "S-9" })); expect(bodies[0]).not.toHaveProperty("asset_generate");
  });
  it("an item on file found in the panel is used as it is, not added again", async () => {
    const { u } = start(); await u.click(plus());
    await u.type(panel().getByLabelText(/^Serial number/), "N-1"); await u.click(await panel().findByRole("option", { name: /Nokia 3310/ }));
    expect(panel().queryByLabelText("Color")).toBeNull();
    await u.click(panel().getByRole("button", { name: "Use this asset" }));
    expect(screen.getByText(/Nokia 3310 is on file/)).toBeInTheDocument(); expect(screen.getByRole("button", { name: "Clear" })).toHaveFocus();
    expect(screen.queryByRole("button", { name: "More details" })).toBeNull();
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ device_id: "d1" }));
  });
  it("what the shop requires of an item stops the job and leads to the full form", async () => {
    device[5].required = true; const { u } = start();
    await u.type(box(), "S-5"); await u.tab(); await save(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Color under More details"); expect(bodies).toHaveLength(0);
    await waitFor(() => expect(screen.getByRole("button", { name: "More details" })).toHaveFocus());
    await u.keyboard("{Enter}"); await u.click(panel().getByRole("button", { name: "Add asset" }));
    expect(panel().getByLabelText(/^Color/)).toHaveFocus();
    await u.type(panel().getByLabelText(/^Color/), "Red"); await u.click(panel().getByRole("button", { name: "Add asset" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ asset_color: "Red" }));
  });
  it("edits the item it was opened on, and refuses another item's number", async () => {
    const { u } = start();
    await u.type(box(), "S-1"); await u.tab(); await u.click(screen.getByRole("button", { name: /^Another/ }));
    await u.click(plus()); await u.type(panel().getByLabelText(/^Serial number/), "S-1"); await u.click(panel().getByRole("button", { name: "Add asset" }));
    expect(panel().getByRole("alert")).toHaveTextContent("Item 1 on this work order has the same number");
    await u.type(panel().getByLabelText(/^Serial number/), "2"); await u.type(panel().getByLabelText("Color"), "Red"); await u.click(panel().getByRole("button", { name: "Add asset" }));
    await save(u); await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ asset_serial: "S-1", asset_color: null, more_items: [{ asset_serial: "S-12", asset_color: "Red" }] });
  });
  it("a shop that keeps no items has no item form", async () => {
    shop.assets = false; start();
    expect(await screen.findByLabelText("What the customer reported")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /full .* form/ })).toBeNull(); expect(screen.queryByRole("button", { name: "More details" })).toBeNull();
  });
});

describe("the full customer form", () => {
  it("adds one contact, chooses them, and the job goes to them", async () => {
    const { u } = start(null);
    await u.type(screen.getByRole("combobox", { name: "Find a customer" }), "Rohan"); await u.click(await screen.findByRole("option", { name: /Add a customer named Rohan/ }));
    await u.click(within(screen.getAllByRole("region", { name: "Customer" })[0]).getByRole("button", { name: "More details" }));
    const p = within(screen.getByRole("dialog", { name: "New customer" }));
    expect(p.getByLabelText(/^Name/)).toHaveValue("Rohan");
    await u.type(p.getByLabelText(/^Phone/), "5550199"); await u.click(p.getByRole("button", { name: "Cancel" }));
    expect(screen.getByLabelText(/^Phone/)).toHaveValue("5550199");
    await u.click(within(screen.getAllByRole("region", { name: "Customer" })[0]).getByRole("button", { name: "More details" }));
    await u.click(within(screen.getByRole("dialog", { name: "New customer" })).getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Change" })).toHaveFocus());
    expect(screen.getAllByText("5550199").length).toBeGreaterThan(0);
    await u.click(screen.getByRole("button", { name: "Generate" })); await waitFor(() => expect(box()).toHaveValue("PHO-1"));
    await save(u); await waitFor(() => expect(bodies).toHaveLength(1));
    expect(people).toHaveLength(1); expect(bodies[0].client_id).toBe("n1"); expect(bodies[0]).not.toHaveProperty("new_client");
  });
  it("Cancel keeps the rest, and the job is not created without it", async () => {
    const { u } = start(null), region = () => within(screen.getAllByRole("region", { name: "Customer" })[0]);
    const form = () => within(screen.getByRole("dialog", { name: "New customer" }));
    await u.type(box(), "S-5"); await u.tab(); await u.click(region().getByRole("button", { name: "Customer" }));
    await u.type(region().getByLabelText(/^Name/), "Ro"); await u.type(region().getByLabelText(/^Phone/), "5550199");
    await u.click(region().getByRole("button", { name: "More details" }));
    await u.type(await form().findByLabelText("Notes"), "Gate 4"); await u.click(form().getByRole("radio", { name: "Company" })); await u.keyboard("{Escape}");
    expect(region().getByText("Not saved yet: Company, Notes")).toBeInTheDocument();
    await save(u); expect(bodies).toHaveLength(0); expect(people).toHaveLength(0);
    expect(region().getByRole("alert")).toHaveTextContent("Company, Notes can't be saved from here. Add the customer under More details, or discard.");
    expect(region().getByRole("button", { name: "More details" })).toHaveFocus();
    await u.keyboard("{Enter}");
    expect(await form().findByLabelText("Notes")).toHaveValue("Gate 4"); expect(form().getByRole("radio", { name: "Company" })).toBeChecked();
    await u.click(form().getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(region().getByRole("button", { name: "Change" })).toBeInTheDocument());
    await save(u); await waitFor(() => expect(bodies).toHaveLength(1));
    expect(people).toEqual([expect.objectContaining({ name: "Ro", client_type: "company", notes: "Gate 4" })]); expect(bodies[0].client_id).toBe("n1");
  });
  it("Search instead drops it, and Discard saves the job with the short fields", async () => {
    const { u } = start(null), region = () => within(screen.getAllByRole("region", { name: "Customer" })[0]);
    const form = () => within(screen.getByRole("dialog", { name: "New customer" }));
    const note = async () => { await u.click(region().getByRole("button", { name: "More details" })); await u.type(await form().findByLabelText("Notes"), "Gate 4"); await u.click(form().getByRole("button", { name: "Cancel" })); };
    await u.type(box(), "S-5"); await u.tab(); await u.click(region().getByRole("button", { name: "Customer" })); await note();
    await u.click(region().getByRole("button", { name: "Search instead" })); await u.click(region().getByRole("button", { name: "Customer" }));
    expect(region().queryByText(/Not saved yet/)).toBeNull();
    await u.type(region().getByLabelText(/^Name/), "Ro"); await u.type(region().getByLabelText(/^Phone/), "5550199"); await note();
    await u.click(region().getByRole("button", { name: "Discard" }));
    await save(u); await waitFor(() => expect(bodies[0]).toMatchObject({ new_client: { name: "Ro", phone: "5550199", email: null } })); expect(people).toHaveLength(0);
  });
});
