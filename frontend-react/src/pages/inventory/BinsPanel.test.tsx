// Bins follows the other lists: main button left, search right, row actions in a menu, and
// ticking rows swaps the headings for the bulk buttons without taking the headings out.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const may = vi.hoisted(() => ({ manage: true }));
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ can: () => may.manage, me: null, loading: false }) }));

import BinsPanel from "./BinsPanel";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const BINS = [{ id: "b1", name: "A1", location_id: "l1", barcode: "BIN-0001", zone: "A", shelf: "1", qty_on_hand: 4 }, { id: "b2", name: "B1", location_id: "l1" }];
let sent: { url: string; method: string; body: any }[] = [];

beforeEach(() => {
  may.manage = true; sent = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url);
    if (init?.method && init.method !== "GET") sent.push({ url: u, method: init.method, body: init.body ? JSON.parse(String(init.body)) : null });
    if (u.includes("/scan/resolve")) return reply({ type: "product", id: "p1", label: "Paste" });
    if (u.includes("/staff/locations")) return reply({ items: [{ id: "l1", name: "Main Shop" }] });
    return reply({ items: BINS });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Bins", () => {
  it("adds bins from a dialog, one after another", async () => {
    render(<BinsPanel />);
    await screen.findByText("A1");
    await userEvent.click(screen.getByRole("button", { name: "New bin" }));
    const dlg = screen.getByRole("dialog");
    await userEvent.type(within(dlg).getByRole("textbox", { name: "Bin name" }), "C1");
    await userEvent.type(within(dlg).getByRole("textbox", { name: "Zone" }), "C");
    await userEvent.click(within(dlg).getByRole("button", { name: "Save and add another" }));
    expect(sent[0]).toMatchObject({ method: "POST", body: { location_id: "l1", name: "C1", zone: "C" } });
    const again = screen.getByRole("dialog");
    expect((within(again).getByRole("textbox", { name: "Bin name" }) as HTMLInputElement).value).toBe("");
    expect((within(again).getByRole("textbox", { name: "Zone" }) as HTMLInputElement).value).toBe("C");
    await userEvent.click(within(again).getByRole("button", { name: "Save" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("edits a bin from its row menu", async () => {
    render(<BinsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Actions for bin A1" }));
    await userEvent.click(screen.getByText("Edit"));
    await userEvent.type(screen.getByRole("textbox", { name: "Bin name" }), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(sent[0]).toMatchObject({ method: "PUT", body: { name: "A1x", zone: "A", shelf: "1" } });
    expect(sent[0].url).toContain("/bins/b1");
  });

  it("hides what the role can't do", async () => {
    may.manage = false;
    render(<BinsPanel />);
    await screen.findByText("A1");
    expect(screen.queryByRole("button", { name: "New bin" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Actions for bin/ })).toBeNull();
  });

  it("shows the bulk bar over the headings, which stay in the row", async () => {
    render(<BinsPanel />);
    await screen.findByText("A1");
    const heads = screen.getAllByRole("columnheader").length;
    await userEvent.click(screen.getByRole("checkbox", { name: "Select bin A1" }));
    const bar = screen.getByRole("region", { name: "Selected bins" });
    expect(bar.closest("thead")).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Print labels" })).toBeTruthy();
    expect(document.querySelectorAll("thead th").length).toBe(heads);
    await userEvent.click(within(bar).getByRole("button", { name: "Clear selection" }));
    expect(screen.queryByRole("region", { name: "Selected bins" })).toBeNull();
  });

  it("searches by code, and says so when a scanned code isn't a bin", async () => {
    render(<BinsPanel />);
    await screen.findByText("A1");
    const box = screen.getByRole("searchbox", { name: "Search bins" });
    await userEvent.type(box, "0001");
    expect(screen.queryByText("B1")).toBeNull();
    await userEvent.clear(box);
    await userEvent.type(box, "zzz{Enter}");
    expect((await screen.findByRole("alert")).textContent).toContain("isn't a bin label");
  });
});
