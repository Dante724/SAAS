// P3-07 settings card: medium toggle, the four check-in buttons, call tracking numbers; greyed
// with the reason for people without "Manage settings".
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const perms = { manage: true };
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ can: (c: string) => (c === "can_manage_settings" ? perms.manage : true) }) };
});
import MarketingCaptureCard from "./MarketingCaptureCard";

const settings = { show_medium: false, kiosk_sources: null, kiosk_buttons: ["Google search", "Google Maps", "Yelp", "Facebook"],
  tracking_numbers: [{ number: "+15550001111", source: "Yelp", campaign: null }] };
let puts: any[] = [];
beforeEach(() => {
  puts = []; perms.manage = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    let json: any = {};
    if (url.includes("/marketing/settings")) {
      if (init?.method === "PUT") { puts.push(body); json = { ...settings, show_medium: !!body.show_medium, tracking_numbers: body.tracking_numbers }; }
      else json = settings;
    } else if (url.includes("lead_source")) json = { items: ["Google search", "Google Maps", "Yelp", "Facebook", "Referral"].map((value) => ({ value })) };
    return { ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("MarketingCaptureCard", () => {
  it("shows the check-in buttons the customer sees and the tracking numbers", async () => {
    render(<MarketingCaptureCard />);
    expect(await screen.findByText("Where customers come from")).toBeInTheDocument();
    for (const b of ["Google search", "Google Maps", "Facebook"]) expect(screen.getAllByText(b).some((el) => el.tagName === "DIV")).toBe(true);
    expect(screen.getByLabelText("Tracking number")).toHaveValue("+15550001111");
    expect(screen.getByRole("switch", { name: "Show medium" })).toHaveAttribute("aria-checked", "false");
  });

  it("saves medium and a new tracking number", async () => {
    render(<MarketingCaptureCard />);
    await userEvent.click(await screen.findByRole("switch", { name: "Show medium" }));
    await userEvent.click(screen.getByRole("button", { name: "+ Add number" }));
    const nums = screen.getAllByLabelText("Tracking number");
    await userEvent.type(nums[1], "+15550002222");
    await userEvent.selectOptions(document.getElementById("mk-num-1") as HTMLSelectElement, "Referral");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ show_medium: true, reset_kiosk_sources: true });
    expect(puts[0].tracking_numbers).toEqual([{ number: "+15550001111", source: "Yelp", campaign: null }, { number: "+15550002222", source: "Referral" }]);
  });

  it("is hidden for people without Manage settings, with no permission note", async () => {
    perms.manage = false;
    const { container } = render(<MarketingCaptureCard />);
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByText(/Needs the Manage settings right/)).toBeNull();
    expect(screen.queryByRole("switch", { name: "Show medium" })).toBeNull();
  });

  it("is open to people with Manage settings", async () => {
    render(<MarketingCaptureCard />);
    expect(await screen.findByRole("switch", { name: "Show medium" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "+ Add number" })).toBeEnabled();
  });
});
