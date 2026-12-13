// Polish: when the server refuses a change (e.g. the home currency, once money is recorded), its
// sentence shows plainly beside Save changes, with no "Failed:" prefix and no dark toast.
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: null, can: () => true, loading: false }) }));
vi.mock("../../components/CurrencyManager", () => ({ default: () => null }));
vi.mock("../../components/sense/Sense", () => ({ SenseSettingsSection: () => null }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async () => ({})), put: vi.fn() } }));

import GeneralSettings from "./GeneralSettings";

const OPTS = { countries: [], timezones: [], currencies: [["INR", "₹"], ["CHF", "CHF"]] as [string, string][], docLangs: [], industries: [] } as any;
const MSG = "Home currency can't change once invoices exist, because past amounts are in USD. Contact support if it was set up wrong.";

describe("GeneralSettings save refusal", () => {
  it("shows the server's message inline by the Save bar, with no Failed: prefix", async () => {
    const co = { name: "Shop", currency_code: "CHF", currency: "CHF" };
    const onSave = vi.fn(async () => { throw new Error(MSG); });
    render(<GeneralSettings co={co} setCo={() => {}} saved={{ current: { ...co, currency_code: "INR", currency: "₹" } }}
      onSave={onSave} rebuilding={false} onRebuild={() => {}} opts={OPTS} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save changes" }));
    const msg = await screen.findByRole("status");
    expect(msg).toHaveTextContent(MSG);
    expect(msg.textContent).not.toMatch(/Failed/);
    expect(msg.className).toMatch(/rose/);
  });

  it("leaves no empty gap under the Save bar (the old floating-bar padding is gone)", () => {
    const co = { name: "Shop" };
    const { container } = render(<GeneralSettings co={co} setCo={() => {}} saved={{ current: co }}
      onSave={async () => {}} rebuilding={false} onRebuild={() => {}} opts={OPTS} />);
    expect((container.firstChild as HTMLElement).className).not.toMatch(/\bpb-/);
  });

  it("has one switch for part arrived alerts, and changing it can be saved", async () => {
    const co = { name: "Shop", part_arrived_alerts: true };
    const setCo = vi.fn();
    const props = { setCo, saved: { current: co }, onSave: async () => {}, rebuilding: false, onRebuild: () => {}, opts: OPTS };
    const { rerender } = render(<GeneralSettings co={co} {...props} />);
    const sw = screen.getByRole("switch", { name: "Part arrived alerts" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    await userEvent.setup().click(sw);
    const next = setCo.mock.calls[0][0];
    expect((typeof next === "function" ? next(co) : next).part_arrived_alerts).toBe(false);
    rerender(<GeneralSettings co={{ ...co, part_arrived_alerts: false }} {...props} />);
    expect(screen.getByRole("button", { name: "Save changes" })).toBeEnabled();
  });
});
