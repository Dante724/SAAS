// A settings page whose load failed used to show every setting as off or blank, and the next save
// wrote those blanks over the shop's real settings. It must say so and save nothing until it loads.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";

const { get, put } = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(async () => ({})) }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: null, can: () => true, loading: false }) }));
vi.mock("../../api/client", async (orig) => ({
  ...(await orig<typeof import("../../api/client")>()),
  api: { get: (...a: unknown[]) => get(...a), put, post: vi.fn(async () => ({})), patch: vi.fn(), del: vi.fn() },
}));

import { InventoryPage, PricingPage } from "./PricingInventory";
import { FeedbackSettingsEditor } from "./SettingsHub";
import PublicPagesSettings from "./PublicPagesSettings";
import { DeviceLimitCard } from "./TeamSettings";
import BrandDocumentsPage from "./documents/BrandDocumentsPage";

const noop = () => {};
const PAGES: { name: string; url: string; data: unknown; page: ReactElement; loaded: () => Promise<unknown> }[] = [
  { name: "Inventory", url: "/staff/inventory-settings", data: { enable_bins: true, enable_reservations: true, po_approval_threshold: 500, sku_template: "{C:5}" },
    page: <InventoryPage warehouses={[]} currency="$" onAdd={noop} onEdit={noop} onDelete={noop} />,
    loaded: async () => expect(await screen.findByRole("switch", { name: "Hold parts for a job" })).toHaveAttribute("aria-checked", "true") },
  { name: "Pricing", url: "/pricing/defaults", data: { min_margin_pct: 35, margin_guard: "block", discount_approval_pct: 10 },
    page: <PricingPage types={[]} currency="$" onEdit={noop} onDelete={noop} tiers={null} />,
    loaded: () => screen.findByDisplayValue("35") },
  { name: "Customer feedback", url: "/feedback/settings", data: { settings: { active: true, trigger_status_id: "s", heading: "Our own heading" } },
    page: <FeedbackSettingsEditor />, loaded: () => screen.findByDisplayValue("Our own heading") },
  { name: "Public pages", url: "/staff/public-pages", data: { slug: "my-shop", appointment_enabled: true },
    page: <PublicPagesSettings shopName="Shop" StatusPicker={() => null} />, loaded: () => screen.findByDisplayValue("my-shop") },
  { name: "Devices per person", url: "/staff/company", data: { max_sessions_per_login: 3 },
    page: <DeviceLimitCard onFlash={noop} />, loaded: async () => expect(await screen.findByLabelText("Devices per person")).toHaveValue("3") },
  { name: "Brand and documents", url: "/staff/company", data: { logo_data: "", company_note: "90 day warranty" },
    page: <BrandDocumentsPage templates={[]} reload={noop} onOpenEditor={noop} onAllTemplates={noop} />, loaded: () => screen.findByDisplayValue("90 day warranty") },
];

let broken = true;
beforeEach(() => { broken = true; get.mockReset(); put.mockClear(); });

describe("settings that didn't load", () => {
  it.each(PAGES)("$name: says so, saves nothing, and Try again brings the real settings", async ({ url, data, page, loaded }) => {
    get.mockImplementation(async (u: string) => {
      if (u !== url) return u === "/branding" ? {} : { items: [] };
      if (broken) throw new Error("offline");
      return data;
    });
    const u = userEvent.setup();
    render(<MemoryRouter>{page}</MemoryRouter>);
    expect(await screen.findByRole("alert")).toHaveTextContent(/didn't load/i);
    for (const s of screen.queryAllByRole("switch")) expect(s).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull();
    expect(put).not.toHaveBeenCalled();

    broken = false;
    await u.click(screen.getByRole("button", { name: "Try again" }));
    await loaded();
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(put).not.toHaveBeenCalled();
  });
});

it("a role that isn't shown the approval limit never sends it back as 0", async () => {
  get.mockImplementation(async (u: string) => u === "/staff/inventory-settings" ? { enable_bins: false, enable_reservations: false } : { items: [] });
  const u = userEvent.setup();
  render(<MemoryRouter><InventoryPage warehouses={[]} currency="$" onAdd={noop} onEdit={noop} onDelete={noop} /></MemoryRouter>);
  await u.click(await screen.findByRole("switch", { name: "Hold parts for a job" }));
  expect(screen.queryByText("Require approval for large purchase orders")).toBeNull();
  await u.click(screen.getByRole("button", { name: /^Save/ }));
  await waitFor(() => expect(put).toHaveBeenCalled());
  expect((put.mock.calls as any)[0][1]).not.toHaveProperty("po_approval_threshold");
});
