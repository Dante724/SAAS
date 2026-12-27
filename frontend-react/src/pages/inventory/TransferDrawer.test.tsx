// Transfers can be sent and received from the web app (they used to stay drafts: the API had the
// steps, the screen only created them). Send = draft → ready → in transit; Receive = count what
// arrived (POST /receive), then complete so the stock lands.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
let mayManage = true;
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: (c?: string) => c !== "can_manage_inventory" || mayManage }) }));
let confirmOk = true;
vi.mock("../../lib/dialog", () => ({ confirmDialog: vi.fn(async () => confirmOk) }));

import TransferDrawer, { nextTransferAction } from "./TransferDrawer";

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let status = "draft";
let calls: { m: string; url: string; body?: any }[] = [];
let failStatus: string | null = null;
const T = () => ({
  id: "t1", transfer_number: "TR-7", status, from_location: "Main", to_location: "Branch",
  lines: [
    { id: "l1", part_id: "p1", part_name: "iPhone 13 screen", qty: 3, qty_received: null, serials: [] },
    { id: "l2", part_id: "p2", part_name: "iPhone 13", qty: 2, qty_received: null, serials: ["SN-A", "SN-B"] },
  ],
  events: [], total_value: 120,
});

beforeEach(() => {
  status = "draft"; calls = []; mayManage = true; confirmOk = true; failStatus = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const m = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ m, url, body });
    if (m === "GET" && url.startsWith("/api/transfers/t1")) return reply(200, T());
    if (m === "PATCH" && url === "/api/transfers/t1/status") {
      if (failStatus === body.status) return reply(409, { detail: "Not enough stock at Main" });
      status = body.status; return reply(200, { ok: true, status });
    }
    if (m === "POST" && url === "/api/transfers/t1/receive") { status = "received"; return reply(200, { ok: true, status, discrepancies: 0 }); }
    return reply(404, {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const writes = () => calls.filter((c) => c.m !== "GET").map((c) => [c.m, c.url.replace("/api/transfers/t1", ""), c.body]);
const footerButtons = () => within(screen.getByRole("dialog")).getAllByRole("button").filter((b) => ["Send", "Receive", "Close"].includes(b.textContent || ""));

describe("nextTransferAction", () => {
  it("send before it ships, receive once it has, nothing when finished", () => {
    expect(nextTransferAction("draft")).toBe("send");
    expect(nextTransferAction("ready")).toBe("send");
    expect(nextTransferAction("in_transit")).toBe("receive");
    expect(nextTransferAction("received")).toBe("receive");
    expect(nextTransferAction("completed")).toBeNull();
    expect(nextTransferAction("canceled")).toBeNull();
  });
});

describe("TransferDrawer", () => {
  it("Send on a draft: ready, then in transit; Send is the first (left) footer button", async () => {
    const changed = vi.fn();
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={changed} />);
    await screen.findByText("iPhone 13 screen");
    expect(footerButtons().map((b) => b.textContent)).toEqual(["Send", "Close"]);
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Sent. It's now in transit.");
    expect(writes()).toEqual([["PATCH", "/status", { status: "ready" }], ["PATCH", "/status", { status: "in_transit" }]]);
    expect(changed).toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Receive" })).toBeEnabled();
  });

  it("a transfer left packed ('ready') sends on with one step", async () => {
    status = "ready";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Send" }));
    await waitFor(() => expect(writes()).toEqual([["PATCH", "/status", { status: "in_transit" }]]));
  });

  it("a refused Send says why", async () => {
    failStatus = "ready";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not enough stock at Main");
  });

  it("Receive: posts what arrived (serials by unit), then completes so the stock lands", async () => {
    status = "in_transit";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Receive" }));
    await screen.findByText(/Received at Branch/);
    expect(writes()).toEqual([
      ["POST", "/receive", { lines: [{ line_id: "l1", qty_received: 3 }, { line_id: "l2", qty_received: 2, serials: ["SN-A", "SN-B"] }] }],
      ["PATCH", "/status", { status: "completed" }],
    ]);
  });

  it("Receive short: asks first, and sends the counts and serials that arrived", async () => {
    status = "in_transit";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    const qty = await screen.findByLabelText("Arrived: iPhone 13 screen");
    await userEvent.clear(qty); await userEvent.type(qty, "2");
    await userEvent.click(screen.getByRole("checkbox", { name: "SN-B" }));
    await userEvent.click(screen.getByRole("button", { name: "Receive" }));
    await waitFor(() => expect(writes()[0]).toEqual(["POST", "/receive", { lines: [{ line_id: "l1", qty_received: 2 }, { line_id: "l2", qty_received: 1, serials: ["SN-A"] }] }]));
  });

  it("more arrived than was sent: Receive is greyed and says why", async () => {
    status = "in_transit";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    const qty = await screen.findByLabelText("Arrived: iPhone 13 screen");
    await userEvent.clear(qty); await userEvent.type(qty, "5");
    expect(screen.getByRole("button", { name: "Receive" })).toBeDisabled();
    expect(screen.getByText("Arrived can't be more than was sent.")).toBeInTheDocument();
  });

  it("without inventory rights: Send isn't shown and there's no permission note", async () => {
    mayManage = false;
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByText("iPhone 13 screen");
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    expect(screen.getAllByRole("button", { name: "Close" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("without inventory rights: an arriving transfer is read-only, no Receive and no count boxes", async () => {
    mayManage = false; status = "in_transit";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByText("iPhone 13 screen");
    expect(screen.queryByRole("button", { name: "Receive" })).toBeNull();
    expect(screen.queryByLabelText("Arrived: iPhone 13 screen")).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "SN-B" })).toBeNull();
  });

  it("a received transfer offers no action", async () => {
    status = "completed";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByText("iPhone 13 screen");
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Receive" })).toBeNull();
  });
});
