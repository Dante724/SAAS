// PR C2: the manager's PIN dialog. It opens only when the server says a sale or refund is over the
// person's limit, lists who can approve it here, and answers with a one-time approval id.
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { approvalNeeded, managerApprovalDialog } from "./dialog";
import { ApiError } from "../api/client";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
type Call = { method: string; path: string; search: string; body: any };
let calls: Call[] = [];
let approvers: { id: string; name: string }[] = [];
let approve: (body: any) => Response = () => reply({ approval_id: "ap1" }, 201);

beforeEach(() => {
  calls = [];
  approvers = [{ id: "m1", name: "Maya Manager" }, { id: "o1", name: "Olga Owner" }];
  approve = () => reply({ approval_id: "ap1" }, 201);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method, path: u.pathname, search: u.search, body });
    if (u.pathname === "/api/manager-approvals/approvers") return reply({ items: approvers });
    if (u.pathname === "/api/manager-approvals" && method === "POST") return approve(body);
    return reply({});
  }));
});
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

const ASK = { message: "This discount (30%) is over your 25% limit. Ask a manager to enter their PIN.", action: "sale.discount", body: { lines: [{ kind: "product", ref_id: "p1", qty: 1, unit_price: 70 }] }, pct: 30 };

async function open(ask = ASK) {
  let result: string | null | undefined;
  await act(async () => { managerApprovalDialog(ask).then((v) => { result = v; }); });
  const dlg = await screen.findByRole("dialog", { name: "A manager's PIN is needed" });
  return { dlg, result: () => result };
}

describe("managerApprovalDialog", () => {
  it("shows the server's sentence, asks only managers who can approve this %, and puts Approve first", async () => {
    const { dlg } = await open();
    expect(within(dlg).getByText(ASK.message)).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.path === "/api/manager-approvals/approvers")).toBe(true));
    const q = new URLSearchParams(calls.find((c) => c.path === "/api/manager-approvals/approvers")!.search);
    expect(q.get("action")).toBe("sale.discount");
    expect(q.get("pct")).toBe("30");
    await within(dlg).findByRole("option", { name: "Maya Manager" });
    const buttons = within(dlg).getAllByRole("button").filter((b) => !b.hidden && b.getAttribute("aria-label") !== "Close");   // the header X aside
    expect(buttons.map((b) => b.textContent)).toEqual(["Approve", "Cancel"]);   // main action on the left
    const pin = within(dlg).getByLabelText("Their PIN");
    expect(pin).toHaveAttribute("type", "password");
    expect(pin).toHaveAttribute("inputmode", "numeric");
  });

  it("sends the manager, PIN, reason and the same body, and resolves to the approval id", async () => {
    const { dlg, result } = await open();
    await within(dlg).findByRole("option", { name: "Maya Manager" });
    fireEvent.change(within(dlg).getByLabelText("Manager"), { target: { value: "m1" } });
    fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "4826" } });
    fireEvent.change(within(dlg).getByLabelText("Reason"), { target: { value: "Price match" } });
    await act(async () => { fireEvent.click(within(dlg).getByRole("button", { name: "Approve" })); });
    await waitFor(() => expect(result()).toBe("ap1"));
    const sent = calls.find((c) => c.path === "/api/manager-approvals" && c.method === "POST")!.body;
    expect(sent).toEqual({ action: "sale.discount", approver_id: "m1", pin: "4826", reason: "Price match", body: ASK.body });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("checks the fields in plain words before asking the server", async () => {
    const { dlg } = await open();
    await within(dlg).findByRole("option", { name: "Maya Manager" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Approve" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("Choose the manager who is approving.");
    fireEvent.change(within(dlg).getByLabelText("Manager"), { target: { value: "m1" } });
    fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "12" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Approve" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("4 to 6 digits");
    fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "4826" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Approve" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("Add a short reason");
    expect(calls.some((c) => c.path === "/api/manager-approvals" && c.method === "POST")).toBe(false);
  });

  it("a wrong PIN shows the server's sentence, clears the PIN and stays open", async () => {
    approve = () => reply({ detail: "That PIN didn't match. Check with Maya Manager and try again." }, 403);
    const { dlg, result } = await open();
    await within(dlg).findByRole("option", { name: "Maya Manager" });
    fireEvent.change(within(dlg).getByLabelText("Manager"), { target: { value: "m1" } });
    fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "1111" } });
    fireEvent.change(within(dlg).getByLabelText("Reason"), { target: { value: "x" } });
    await act(async () => { fireEvent.click(within(dlg).getByRole("button", { name: "Approve" })); });
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("That PIN didn't match. Check with Maya Manager and try again.");
    expect(within(dlg).getByLabelText("Their PIN")).toHaveValue("");
    expect(result()).toBeUndefined();
  });

  it("too many tries: the server's wait message is shown as it is", async () => {
    approve = () => reply({ detail: "Too many wrong PINs for Maya Manager. Wait 15 minutes or ask another manager." }, 429);
    const { dlg } = await open();
    await within(dlg).findByRole("option", { name: "Maya Manager" });
    fireEvent.change(within(dlg).getByLabelText("Manager"), { target: { value: "m1" } });
    fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "1111" } });
    fireEvent.change(within(dlg).getByLabelText("Reason"), { target: { value: "x" } });
    await act(async () => { fireEvent.click(within(dlg).getByRole("button", { name: "Approve" })); });
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("Wait 15 minutes or ask another manager.");
  });

  it("Cancel and Escape back out with null", async () => {
    const a = await open();
    fireEvent.click(within(a.dlg).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(a.result()).toBeNull());
    const b = await open();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(b.result()).toBeNull());
  });

  it("with nobody able to approve, it says so and Approve is greyed", async () => {
    approvers = [];
    const { dlg } = await open();
    expect(await within(dlg).findByText(/No one here can approve this yet/)).toBeInTheDocument();
    expect(within(dlg).getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("one manager on shift is picked already", async () => {
    approvers = [{ id: "m1", name: "Maya Manager" }];
    const { dlg } = await open();
    await waitFor(() => expect(within(dlg).getByLabelText("Manager")).toHaveValue("m1"));
  });
});

describe("approvalNeeded", () => {
  it("reads a needs_approval answer and ignores everything else", () => {
    const e = new ApiError(409, JSON.stringify({ detail: { code: "needs_approval", action: "refund.other_tender", message: "This sale was paid by card.", amount: 20, cash_room: 0 } }));
    expect(approvalNeeded(e)).toEqual({ action: "refund.other_tender", message: "This sale was paid by card.", pct: null });
    expect(e.message).toBe("This sale was paid by card.");   // the plain sentence for anything that shows it
    expect(approvalNeeded(new ApiError(403, JSON.stringify({ detail: { code: "discount_denied", message: "Your role can't give discounts." } })))).toBeNull();
    expect(approvalNeeded(new ApiError(409, JSON.stringify({ detail: "Open the cash drawer first, then refund." })))).toBeNull();
    expect(approvalNeeded(new Error("x"))).toBeNull();
  });
});
