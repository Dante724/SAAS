// Settings › General: one page, a Save at the end of each section (only that section's fields go
// to the server), and a warning before leaving with unsaved changes.
import { describe, it, expect, vi, afterEach } from "vitest";
import { useState } from "react";
import { render, screen, within, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: null, can: () => true, loading: false }) }));
vi.mock("../../components/CurrencyManager", () => ({ default: () => null }));
vi.mock("../../components/sense/Sense", () => ({ SenseSettingsSection: () => null }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async () => ({})), put: vi.fn() } }));

import GeneralSettings from "./GeneralSettings";
import { confirmLeave } from "../../lib/unsavedChanges";

const OPTS = { countries: [], timezones: [], currencies: [["INR", "₹"], ["CHF", "CHF"]] as [string, string][], docLangs: [], industries: [] } as any;
const MSG = "Home currency can't change once invoices exist, because past amounts are in USD. Contact support if it was set up wrong.";
const LEAVE = "You have unsaved changes.";

/** The hub owns `co` and the last-saved copy; this stands in for it. */
function Host({ initial, onSave, children }: { initial: any; onSave: (patch: any) => Promise<unknown>; children?: any }) {
  const [co, setCo] = useState<any>(initial);
  const [saved] = useState(() => ({ current: initial }));
  return (
    <>
      {children}
      <GeneralSettings co={co} setCo={setCo} saved={saved} onSave={onSave} rebuilding={false} onRebuild={() => {}} opts={OPTS} />
    </>
  );
}
const section = (name: string) => screen.getByRole("region", { name });
const saveIn = (name: string) => within(section(name)).getByRole("button", { name: /^(Save|Saving…|Saved)$/ });

afterEach(() => { cleanup(); document.body.innerHTML = ""; });

describe("Settings › General: a Save per section", () => {
  it("editing a field enables only that section's Save", async () => {
    const u = userEvent.setup();
    render(<Host initial={{ name: "Shop", company_note: "" }} onSave={async () => {}} />);
    for (const s of ["Shop details", "On your paperwork", "Time tracking", "Rules and security"]) expect(saveIn(s)).toBeDisabled();
    await u.type(within(section("On your paperwork")).getByLabelText("Note at the bottom of documents"), "Thanks");
    expect(saveIn("On your paperwork")).toBeEnabled();
    for (const s of ["Shop details", "Time tracking", "Rules and security"]) expect(saveIn(s)).toBeDisabled();
  });

  it("Save sends only that section's fields, then shows Saved and turns off", async () => {
    const u = userEvent.setup();
    let release: () => void = () => {};
    const onSave = vi.fn((_p: any) => new Promise<void>((r) => { release = r; }));
    render(<Host initial={{ name: "Shop", company_phone: "1", clock_wo_enabled: false }} onSave={onSave} />);
    await u.click(screen.getByRole("switch", { name: "Job and task timer" }));
    await u.clear(within(section("Shop details")).getByLabelText("Shop name"));
    await u.type(within(section("Shop details")).getByLabelText("Shop name"), "New name");
    await u.click(saveIn("Time tracking"));
    expect(onSave).toHaveBeenCalledTimes(1);
    const sent = onSave.mock.calls[0][0];
    expect(Object.keys(sent).sort()).toEqual(["clock_attendance_enabled", "clock_labour_billing", "clock_wo_enabled"]);
    expect(sent.clock_wo_enabled).toBe(true);
    expect(saveIn("Time tracking")).toHaveTextContent("Saving…");
    release();
    expect(await within(section("Time tracking")).findByRole("button", { name: "Saved" })).toBeDisabled();
    expect(saveIn("Shop details")).toBeEnabled();           // the other section keeps its edit
  });

  it("shows the server's refusal beside that section's Save, with no Failed: prefix", async () => {
    const u = userEvent.setup();
    const onSave = vi.fn(async () => { throw new Error(MSG); });
    render(<Host initial={{ name: "Shop", currency_code: "INR", currency: "₹" }} onSave={onSave} />);
    await u.clear(within(section("Region, money and language")).getByLabelText("Currency symbol"));
    await u.type(within(section("Region, money and language")).getByLabelText("Currency symbol"), "CHF");
    await u.click(saveIn("Region, money and language"));
    const msg = await within(section("Region, money and language")).findByRole("status");
    expect(msg).toHaveTextContent(MSG);
    expect(msg.textContent).not.toMatch(/Failed/);
    expect(msg.className).toMatch(/rose/);
    expect(saveIn("Region, money and language")).toBeEnabled();   // still unsaved, can try again
  });

  it("has one switch for part arrived alerts, and changing it can be saved", async () => {
    const u = userEvent.setup();
    const onSave = vi.fn(async (_p: any) => {});
    render(<Host initial={{ name: "Shop", part_arrived_alerts: true }} onSave={onSave} />);
    const sw = screen.getByRole("switch", { name: "Part arrived alerts" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    await u.click(sw);
    await u.click(saveIn("Waiting for parts"));
    expect(onSave).toHaveBeenCalledWith({ part_arrived_alerts: false });
  });

  it("keeps helper text short: no grey line restates its label", () => {
    render(<Host initial={{ name: "Shop" }} onSave={async () => {}} />);
    expect(screen.queryByText("Shop attendance")).toBeNull();
    expect(screen.queryByText("Track time spent on jobs")).toBeNull();
    expect(screen.queryByText(/Shown on every document and message/)).toBeNull();
  });
});

describe("Settings › General: leaving with unsaved changes", () => {
  it("asks before following a link while a section is unsaved, and stays on Keep editing", async () => {
    const u = userEvent.setup();
    const followed = vi.fn((e: any) => e.preventDefault());
    render(<Host initial={{ name: "Shop" }} onSave={async () => {}}><a href="/orders" onClick={followed}>Orders</a></Host>);
    await u.click(screen.getByRole("link", { name: "Orders" }));
    expect(followed).toHaveBeenCalledTimes(1);               // clean: no question
    expect(screen.queryByText(LEAVE)).toBeNull();

    await u.type(within(section("Shop details")).getByLabelText("Phone"), "555");
    await u.click(screen.getByRole("link", { name: "Orders" }));
    expect(await screen.findByText(LEAVE)).toBeInTheDocument();
    expect(followed).toHaveBeenCalledTimes(1);               // held until answered
    const stay = screen.getByRole("button", { name: "Keep editing" });
    expect(stay).toHaveFocus();                              // safe choice is the main, focused one
    expect(stay.compareDocumentPosition(screen.getByRole("button", { name: "Discard changes" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await u.click(stay);
    expect(followed).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(LEAVE)).toBeNull();

    await u.click(screen.getByRole("link", { name: "Orders" }));
    await u.click(await screen.findByRole("button", { name: "Discard changes" }));
    expect(followed).toHaveBeenCalledTimes(2);
  });

  it("confirmLeave (the hub's other settings pages) asks only while something is unsaved", async () => {
    const u = userEvent.setup();
    render(<Host initial={{ name: "Shop" }} onSave={async () => {}} />);
    await expect(confirmLeave()).resolves.toBe(true);
    await u.type(within(section("Shop details")).getByLabelText("Phone"), "5");
    const answer = confirmLeave();
    await u.click(await screen.findByRole("button", { name: "Keep editing" }));
    await expect(answer).resolves.toBe(false);
  });

  it("warns on closing the tab while unsaved", async () => {
    const u = userEvent.setup();
    render(<Host initial={{ name: "Shop" }} onSave={async () => {}} />);
    const clean = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);
    await u.type(within(section("Shop details")).getByLabelText("Phone"), "5");
    const dirty = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
  });
});
