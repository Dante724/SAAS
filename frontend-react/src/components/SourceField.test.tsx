// P3-09 source field: shows "Source · Campaign", edits with the shop's own lists, saves as a
// correction, and is greyed with the reason for people without "Create tickets".
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const perms = { create: true };
vi.mock("../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ can: (c: string) => (c === "can_create_tickets" ? perms.create : true) }) };
});
import SourceField, { describeSource, NO_RIGHT, resetMediumSetting } from "./SourceField";

let puts: { url: string; body: any }[] = [];
let showMedium = false;
beforeEach(() => {
  puts = []; perms.create = true; showMedium = false; resetMediumSetting();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    let json: any = {};
    if (url.includes("/marketing/settings")) json = { show_medium: showMedium };
    else if (url.includes("/marketing/source/")) { puts.push({ url, body }); json = body; }
    else if (url.includes("by-key/lead_source")) json = { items: ["Google Maps", "Yelp", "Referral"].map((value) => ({ value })) };
    else if (url.includes("by-key/campaign")) json = { items: ["Spring promo"].map((value) => ({ value })) };
    return { ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
});
afterEach(() => vi.unstubAllGlobals());

const yelp = { source: "Yelp", campaign: "Spring promo", medium: "cpc" };

describe("SourceField", () => {
  it("describes the source in one line", () => {
    expect(describeSource(null)).toBe("Not recorded");
    expect(describeSource(yelp)).toBe("Yelp · Spring promo");
    expect(describeSource(yelp, true)).toBe("Yelp · Spring promo · cpc");
  });

  it("shows the recorded source and saves a correction", async () => {
    const onSaved = vi.fn();
    render(<SourceField entity="order" id="o1" value={yelp} onSaved={onSaved} />);
    expect(screen.getByText("Yelp · Spring promo")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Edit source" }));
    expect(screen.getByText("The change is saved in the activity log.")).toBeInTheDocument();
    const [src] = screen.getAllByRole("combobox");
    await waitFor(() => expect(src).not.toBeDisabled());
    await userEvent.selectOptions(src, "Google Maps");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].url).toContain("/marketing/source/order/o1");
    // a different source drops the hidden medium that came with the old one
    expect(puts[0].body).toEqual({ source: "Google Maps", campaign: "Spring promo", medium: null });
    expect(await screen.findByText("Google Maps · Spring promo")).toBeInTheDocument();
    expect(onSaved).toHaveBeenCalled();
  });

  it("shows medium only when the shop turns it on", async () => {
    showMedium = true;
    render(<SourceField entity="lead" id="l1" value={yelp} />);
    expect(await screen.findByText("Yelp · Spring promo · cpc")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Edit source" }));
    expect(screen.getByLabelText("Medium")).toHaveValue("cpc");
  });

  it("lets a client's first source through with the client-edit right, not a change", () => {
    perms.create = false;
    const { unmount } = render(<SourceField entity="client" id="c1" value={null} firstRight="can_create_clients" />);
    expect(screen.getByRole("button", { name: "Edit source" })).toBeEnabled();
    unmount();
    render(<SourceField entity="client" id="c1" value={yelp} firstRight="can_create_clients" />);
    expect(screen.getByRole("button", { name: "Edit source" })).toBeDisabled();
    expect(screen.getByText(NO_RIGHT)).toBeInTheDocument();
  });

  it("is greyed with the reason without the Create tickets right", () => {
    perms.create = false;
    render(<SourceField entity="client" id="c1" value={null} />);
    expect(screen.getByText("Not recorded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit source" })).toBeDisabled();
    expect(screen.getByText(NO_RIGHT)).toBeInTheDocument();
  });
});
