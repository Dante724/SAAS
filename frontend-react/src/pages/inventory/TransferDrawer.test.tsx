// QA H4: a stock transfer opens in a drawer that offers the next step the server allows
// (ready, sent, check what arrived, complete, cancel), sends each step once on a double click,
// and tells the page to refresh stock.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const dialogs = vi.hoisted(() => ({ confirm: vi.fn(async () => true) }));
vi.mock("../../lib/dialog", () => ({ confirmDialog: dialogs.confirm, alertDialog: vi.fn(async () => {}) }));

import TransferDrawer, { nextTransferStep } from "./TransferDrawer";

const LINES = [
  { id: "l1", line_id: "l1", part_id: "p1", part_name: "Screen", sku: "S-1", qty: 4, qty_received: null, serials: [] },
  { id: "l2", line_id: "l2", part_id: "p2", part_name: "Phone", sku: "PH-1", qty: 2, qty_received: null, serials: ["IMEI-A", "IMEI-B"] },
];
const T = (status: string) => ({ id: "t1", transfer_number: "TR-0007", status, from_location: "Main shop", to_location: "Back store",
  from_location_id: "locA", to_location_id: "locB", note: null, lines: LINES, events: [],
  stages: ["draft", "ready", "in_transit", "received", "completed"], stage_index: 0 });

let calls: { method: string; url: string; body?: any }[] = [];
let status = "draft";
let release: (() => void) | null = null;
let failReload = false;
const reply = (body: unknown, code = 200) => ({ ok: code < 400, status: code, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; status = "draft"; release = null; failReload = false; dialogs.confirm.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });
    if (url === "/api/transfers/t1" && method === "GET") return failReload && calls.length > 2 ? reply({ detail: "Server hiccup" }, 500) : reply(T(status));
    if (url === "/api/transfers/t1/status" && method === "PATCH") {
      await new Promise<void>((r) => { release = r; });          // still in flight while the second click lands
      status = body.status;
      return reply({ ok: true, status });
    }
    if (url === "/api/transfers/t1/receive" && method === "POST") { status = "received"; return reply({ ok: true, status, discrepancies: 1 }); }
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const sent = (m: string, u: string) => calls.filter((c) => c.method === m && c.url === u);

describe("nextTransferStep", () => {
  it("follows the server's order and stops at the end", () => {
    expect(nextTransferStep("draft")).toBe("ready");
    expect(nextTransferStep("ready")).toBe("in_transit");
    expect(nextTransferStep("in_transit")).toBe("received");
    expect(nextTransferStep("received")).toBe("completed");
    expect(nextTransferStep("completed")).toBeNull();
    expect(nextTransferStep("canceled")).toBeNull();
  });
});

describe("Transfer drawer", () => {
  it("shows the lines and moves a draft to ready once on a double click", async () => {
    const u = userEvent.setup();
    const changed = vi.fn();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={changed} />);
    expect(await screen.findByText("Screen")).toBeInTheDocument();
    expect(screen.getByText(/Takes the items off the shelf at Main shop/)).toBeInTheDocument();
    const ready = screen.getByRole("button", { name: /Mark ready to send/ });
    await u.dblClick(ready);
    expect(sent("PATCH", "/api/transfers/t1/status")).toHaveLength(1);
    expect(sent("PATCH", "/api/transfers/t1/status")[0].body).toEqual({ status: "ready" });
    expect(screen.getByRole("button", { name: /Saving/ })).toBeDisabled();
    release!();
    expect(await screen.findByRole("button", { name: /Mark as sent/ })).toBeInTheDocument();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("sends a ready transfer on its way", async () => {
    status = "ready";
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await u.click(await screen.findByRole("button", { name: /Mark as sent/ }));
    release!();
    await vi.waitFor(() => expect(sent("PATCH", "/api/transfers/t1/status")[0].body).toEqual({ status: "in_transit" }));
    expect(await screen.findByRole("button", { name: /Confirm what arrived/ })).toBeInTheDocument();
  });

  it("checks what arrived: counts per line, the serials that came for a serialized line", async () => {
    status = "in_transit";
    const u = userEvent.setup();
    const changed = vi.fn();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={changed} />);
    const count = await screen.findByLabelText("Arrived Screen");
    expect(count).toHaveValue(4);                                    // everything, until someone says otherwise
    await u.clear(count); await u.type(count, "3");
    const phone = screen.getByRole("group", { name: "Arrived Phone" });
    await u.click(within(phone).getByLabelText("IMEI-B"));          // IMEI-B is missing
    await u.click(screen.getByRole("button", { name: /Confirm what arrived/ }));
    await vi.waitFor(() => expect(sent("POST", "/api/transfers/t1/receive")).toHaveLength(1));
    expect(sent("POST", "/api/transfers/t1/receive")[0].body).toEqual({ lines: [
      { line_id: "l1", qty_received: 3 },
      { line_id: "l2", qty_received: 1, serials: ["IMEI-A"] },
    ] });
    expect(await screen.findByRole("button", { name: /Complete and add to stock/ })).toBeInTheDocument();
    expect(changed).toHaveBeenCalled();
  });

  it("completes an arrived transfer, and a finished one offers nothing more", async () => {
    status = "received";
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await u.click(await screen.findByRole("button", { name: /Complete and add to stock/ }));
    release!();
    await vi.waitFor(() => expect(sent("PATCH", "/api/transfers/t1/status")[0].body).toEqual({ status: "completed" }));
    expect(await screen.findByText(/added to Back store/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Cancel transfer/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Mark|Confirm|Complete/ })).toBeNull();
  });

  it("cancels after sending: asks first, and the goods go back to where they came from", async () => {
    status = "in_transit";
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await u.click(await screen.findByRole("button", { name: /Cancel transfer/ }));
    expect(dialogs.confirm).toHaveBeenCalledWith(expect.stringMatching(/back to Main shop/), expect.anything());
    await vi.waitFor(() => expect(sent("PATCH", "/api/transfers/t1/status")).toHaveLength(1));
    expect(sent("PATCH", "/api/transfers/t1/status")[0].body).toEqual({ status: "canceled", return_location_id: "locA" });
    release!();
  });

  it("does nothing when the cancel is not confirmed", async () => {
    dialogs.confirm.mockResolvedValueOnce(false);
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await u.click(await screen.findByRole("button", { name: /Cancel transfer/ }));
    expect(sent("PATCH", "/api/transfers/t1/status")).toHaveLength(0);
  });

  it("is a modal panel that Escape closes", async () => {
    const closed = vi.fn();
    render(<TransferDrawer id="t1" onClose={closed} onChanged={() => {}} />);
    const dlg = await screen.findByRole("dialog", { name: "Transfer TR-0007" });
    expect(dlg).toHaveAttribute("aria-modal", "true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(closed).toHaveBeenCalledTimes(1);
  });

  it("a step that went through is not shown as failed when the reload fails", async () => {
    failReload = true;
    const u = userEvent.setup();
    const changed = vi.fn();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={changed} />);
    await u.click(await screen.findByRole("button", { name: /Mark ready to send/ }));
    release!();
    expect(await screen.findByRole("alert")).toHaveTextContent(/Saved\. Couldn't reload this transfer/);
    expect(screen.getByRole("alert")).not.toHaveTextContent(/Couldn't update/);
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("won't send an empty arrived count (it would read as none arrived)", async () => {
    status = "in_transit";
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await u.clear(await screen.findByLabelText("Arrived Screen"));
    await u.click(screen.getByRole("button", { name: /Confirm what arrived/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter how many Screen arrived (0 if none).");
    expect(sent("POST", "/api/transfers/t1/receive")).toHaveLength(0);
  });

  it("says what to do when no serial of a serialized line is ticked", async () => {
    status = "in_transit";
    const u = userEvent.setup();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    const phone = await screen.findByRole("group", { name: "Arrived Phone" });
    await u.click(within(phone).getByLabelText("IMEI-A"));
    await u.click(within(phone).getByLabelText("IMEI-B"));
    await u.click(screen.getByRole("button", { name: /Confirm what arrived/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Tick each Phone that arrived/);
    expect(sent("POST", "/api/transfers/t1/receive")).toHaveLength(0);
  });

  it("greys the steps with the reason for a role that can't manage inventory", async () => {
    render(<TransferDrawer id="t1" canManage={false} onClose={() => {}} onChanged={() => {}} />);
    const ready = await screen.findByRole("button", { name: /Mark ready to send/ });
    expect(ready).toBeDisabled();
    expect(ready.getAttribute("title")).toMatch(/Manage inventory/);
    expect(screen.getByRole("button", { name: /Cancel transfer/ })).toBeDisabled();
  });
});
