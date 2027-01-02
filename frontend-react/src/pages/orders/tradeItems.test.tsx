// Garments, jewelry, watches and appliances on a new job: the trade's own fields and words, nothing
// asked that its items don't have, and every other shop's form as it was.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const shop = vi.hoisted(() => ({ several: false }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => true, me: { several_items: shop.several } }), hasFeature: () => false }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
vi.mock("../../lib/itemSticker", () => ({ autoPrintSticker: async () => true, autoPrintLabels: async () => 1, printItemSticker: async () => {} }));

import CreateOrderDrawer from "./CreateOrderDrawer";
import AssetDrawer from "./AssetDrawer";
import { resetTerminology } from "../../lib/useTerminology";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ANA = { id: "c1", name: "Ana" };
const group = (label: string) => ({ key: label.toLowerCase(), label });
const TAILOR = { current: "tailoring", describe: {
  asset_label: "Garment", asset_label_plural: "Garments", wo_button: "+ Order", identifier: { primary: "serial", allowed: ["serial"], own: true },
  groups: [group("Shirt"), group("Trousers")],
  item_form: { labels: { brand: "Brand", model: "Description", color: "Color" }, passcode_groups: [], examples: { model: "Navy wool", brand: "Levi's" }, fields: [
    { key: "fabric", label: "Fabric", type: "text", groups: [] },
    { key: "chest", label: "Chest", type: "text", section: "Measurements", groups: ["Shirt"] },
    { key: "inseam", label: "Inseam", type: "text", section: "Measurements", groups: ["Trousers"] }] } } };
const WATCH = { current: "watches", describe: {
  asset_label: "Timepiece", asset_label_plural: "Timepieces", wo_button: "+ Order", identifier: { primary: "serial", allowed: ["serial", "barcode"] },
  groups: [group("Wristwatch"), group("Smartwatch")],
  item_form: { labels: { brand: "Brand", model: "Model", condition: "Condition" }, passcode_groups: ["Smartwatch"], examples: {}, fields: [
    { key: "movement", label: "Movement", type: "select", options: ["Quartz", "Automatic"], groups: ["Wristwatch"] }] } } };
const PHONE = { current: "mobile_phone", describe: { asset_label: "Device", asset_label_plural: "Devices", wo_button: "+ Ticket", identifier: { primary: "imei", allowed: ["imei", "serial"] }, groups: [group("Phone")], item_form: null } };
let trade: any, bodies: any[] = [], item: any = null;

beforeEach(() => {
  shop.several = false; bodies = []; item = null; resetTerminology();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" || init?.method === "PUT") { bodies.push(JSON.parse(String(init.body))); return reply({ id: "o1", order_number: "WO-1", device: { id: "d9" } }); }
    if (url === "/api/settings/industry-template") return reply(trade);
    if (url.startsWith("/api/settings/industry-template/describe")) return reply(TAILOR.describe);
    if (url === "/api/assets/a1") return reply(item);
    if (url.includes("/job-history")) return reply({ id: "c1", name: "Ana", jobs: 0, balance: 0, warranties: [], past_jobs: [] });
    if (url.startsWith("/api/forms/layout?form=device")) return reply({ items: ["asset_type", "condition", "brand", "model", "identifiers"].map((key) => ({ ref: `sys:${key}`, kind: "system", key, label: key, visible: true, required: false })) });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const job = () => { const u = userEvent.setup(); render(<MemoryRouter><CreateOrderDrawer prefillClient={ANA} onClose={() => {}} onCreated={() => {}} /></MemoryRouter>); return u; };

describe("a tailor's new job", () => {
  it("asks for no number and no code, and keeps the measurements on the garment", async () => {
    trade = TAILOR;
    const u = job();
    await screen.findByLabelText("Garment number");
    expect(screen.queryByRole("button", { name: "Generate" })).toBeNull();
    expect(screen.queryByLabelText(/passcode/i)).toBeNull();
    await u.type(screen.getByLabelText("Description"), "Blue linen");
    await u.click(screen.getByRole("button", { name: "More details" }));
    const full = screen.getByRole("dialog", { name: "Garment details" });
    expect(within(full).queryByLabelText("Inseam")).toBeNull();      // a shirt has none
    await u.type(within(full).getByLabelText("Chest"), "40 in");
    await u.click(within(full).getByRole("button", { name: "Add garment" }));
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ asset_type: "Shirt", asset_model: "Blue linen", asset_serial: null, asset_generate: true, asset_custom_data: { chest: "40 in" } });
  });

  it("takes several garments that are only told apart by their group", async () => {
    trade = TAILOR; shop.several = true;
    const u = job();
    await u.selectOptions(await screen.findByLabelText("Group"), "Trousers");
    await u.click(screen.getByRole("button", { name: /^Another/ }));
    await u.click(screen.getByRole("button", { name: /^Another/ }));
    expect(screen.getByText("Choose a group or describe this garment first")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Description"), "White");
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ asset_type: "Trousers", asset_generate: true });
    expect(bodies[0].more_items).toEqual([expect.objectContaining({ asset_type: "Shirt", asset_model: "White", asset_generate: true })]);
  });
});

describe("a watch shop's new job", () => {
  it("has a passcode for a smartwatch only, and still wants a number or Generate", async () => {
    trade = WATCH;
    const u = job();
    await screen.findByRole("option", { name: "Smartwatch" });
    expect(screen.queryByLabelText(/passcode/i)).toBeNull();
    await u.selectOptions(screen.getByLabelText("Group"), "Smartwatch");
    expect(screen.getByLabelText("Timepiece passcode")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    expect(screen.getByText(/or tap Generate if it has none/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });
});

describe("every other shop", () => {
  it("keeps its form", async () => {
    trade = PHONE;
    const u = job();
    await screen.findByLabelText(/^IMEI/);
    expect(screen.getByLabelText("Model")).toHaveAttribute("placeholder", "Galaxy S24 Ultra");
    expect(screen.getByLabelText("Device passcode")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "More details" }));
    expect(document.querySelector("[data-trade-field]")).toBeNull();
  });
});

describe("an item on file", () => {
  it("keeps its trade's fields after the shop moved to another trade", async () => {
    trade = PHONE;
    item = { id: "a1", owner_type: "client", client_id: "c1", owner_name: "Ana", asset_type: "Trousers", model: "Gray flannel", serial: "TRO-000001", template_key: "tailoring", asset_label: "Garment", own_number: true, custom_data: { inseam: "31 in" } };
    render(<MemoryRouter><AssetDrawer assetId="a1" onClose={() => {}} /></MemoryRouter>);
    expect(await screen.findByLabelText("Inseam")).toHaveValue("31 in");
    expect(screen.getByLabelText("Garment number")).toHaveValue("TRO-000001");
    expect(screen.queryByLabelText("Chest")).toBeNull();
  });
});
