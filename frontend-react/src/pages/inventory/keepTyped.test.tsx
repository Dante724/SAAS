// What someone typed stays typed: after an error, after saving something else on the same page, after a
// lost reply. And each screen offers only the step this person may take.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: () => <i />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: () => true }), hasFeature: () => true }));
const asked: string[] = [];
vi.mock("../../lib/dialog", () => ({ confirmDialog: vi.fn(async (m: string) => { asked.push(m); return true; }), alertDialog: vi.fn(async () => {}), promptDialog: vi.fn() }));
import TransferDrawer from "./TransferDrawer";
import PODrawer from "./PODrawer";
import NewPODrawer from "./NewPODrawer";
import StocktakeDrawer from "./StocktakeDrawer";
import StockDocForm from "./StockDocForm";
import SupplierReturnModal from "./SupplierReturnModal";
import DocDrawer from "./DocDrawer";

const R = (status: number, b: any) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => b, text: async () => JSON.stringify(b) }) as Response;
const LOST = { detail: "This Idempotency-Key was already used with a different request" };
type Call = { m: string; u: string; b: any; key: string | null };
let calls: Call[] = [], answer: (m: string, u: string, b: any) => any;
const PHONE = { id: "p", name: "Phone", serialized: true };
beforeEach(() => {
  calls = []; asked.length = 0; answer = () => undefined; localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, i?: any) => {
    const m = i?.method || "GET", u = String(url).replace(/^\/api/, ""), b = typeof i?.body === "string" ? JSON.parse(i.body) : undefined;
    calls.push({ m, u, b, key: new Headers(i?.headers).get("Idempotency-Key") });
    const r = await answer(m, u, b);
    if (r) return r;
    if (u.startsWith("/staff/locations")) return R(200, { items: [{ id: "a", name: "Main" }, { id: "b", name: "Annex" }] });
    if (u.startsWith("/suppliers")) return R(200, { items: [{ id: "s", name: "Acme" }] });
    if (u.startsWith("/settings/warehouses")) return R(200, { items: [{ id: "w", name: "Main stock", location_id: "a", is_default: true }] });
    return R(200, { items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const sent = (m: string, end: string) => calls.filter((c) => c.m === m && c.u.split("?")[0].endsWith(end));
const none = () => {};

describe("a transfer", () => {
  const T = { id: "t", transfer_number: "T1", status: "in_transit", from_location: "Main", to_location: "Annex", from_location_id: "a", to_location_id: "b", events: [] as any[],
    lines: [{ id: "l", part_id: "q", part_name: "Screen", qty: 5, qty_received: null, serials: [] }, { id: "m", part_id: "p", part_name: "Phone", qty: 2, qty_received: null, serials: ["S1", "S2"] }] };
  it("keeps the typed counts and the ticked serials after a failed Receive, and takes only the new status", async () => {
    let t: any = { ...T };
    answer = (m, u) => m === "POST" && u.endsWith("/receive") ? (t = { ...t, status: "received" }, R(500, { detail: "down" })) : u.startsWith("/transfers/t") ? R(200, t) : undefined;
    render(<TransferDrawer id="t" onClose={none} onChanged={none} />);
    const box = await screen.findByLabelText("Arrived: Screen");
    fireEvent.change(box, { target: { value: "3" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "S2" }));
    fireEvent.click(screen.getByRole("button", { name: "Receive" }));
    await screen.findByRole("alert");
    expect(await screen.findByText("Arrived, being checked")).toBeInTheDocument();
    expect(screen.getByLabelText("Arrived: Screen")).toHaveValue("3");
    expect(screen.getByRole("checkbox", { name: "S2" })).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Receive" }));
    await waitFor(() => expect(sent("POST", "/receive")).toHaveLength(2));
    expect(sent("POST", "/receive")[1].b.lines.map((l: any) => l.qty_received)).toEqual([3, 1]);
  });
  it.each([
    ["draft", { edit: true, send: false, receive: true }, ["Edit", "Cancel transfer"], ["Send"]],
    ["draft", { edit: true, send: true, receive: false }, ["Send", "Edit", "Cancel transfer"], []],
    ["ready", { edit: true, send: false, receive: true }, [], ["Send", "Cancel transfer"]],
    ["in_transit", { edit: true, send: true, receive: false }, ["Cancel transfer"], ["Receive"]],
    ["in_transit", { edit: true, send: false, receive: true }, ["Receive"], ["Cancel transfer"]],
  ])("%s with %o shows only what this person may do", async (status, may, shown, hidden) => {
    answer = (_m, u) => u.startsWith("/transfers/t") ? R(200, { ...T, status, may }) : undefined;
    render(<TransferDrawer id="t" onClose={none} onChanged={none} />);
    await screen.findByText("Screen");
    for (const name of shown) expect(screen.getByRole("button", { name })).toBeInTheDocument();
    for (const name of hidden) expect(screen.queryByRole("button", { name })).toBeNull();
  });
  it("a draft's serials are saved also when the product isn't in the list on screen", async () => {
    const draft: any = { ...T, status: "draft", lines: [{ id: "m", part_id: "p", part_name: "Phone", qty: 2, serials: ["S1", "S2"] }] };
    render(<StockDocForm kind="transfer" draft={draft} products={[]} onClose={none} onDone={none} />);
    fireEvent.click(await screen.findByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(sent("PUT", "/transfers/t")).toHaveLength(1));
    expect(sent("PUT", "/transfers/t")[0].b.lines).toEqual([{ part_id: "p", qty: 2, serials: ["S1", "S2"] }]);
    expect(screen.getByText("S1")).toBeInTheDocument();
  });
});

describe("a purchase order being received", () => {
  const PO = { id: "o", po_number: "PO1", status: "ordered", editable: true, total: 50, charges: [], supplier: { id: "s", name: "S" }, match: { status: "unbilled", ordered_qty: 5, received_qty: 1, qty_variance: 0, expected_cost: 10 },
    lines: [{ id: "l", part_id: "x", part: "Screen", qty_ordered: 5, qty_received: 0, unit_cost: 10 }, { id: "s", part_id: "p", part: "Phone", qty_ordered: 2, qty_received: 0, unit_cost: 10, serialized: true }] };
  let sendStatus = 200, receive: () => any = () => R(200, { status: "partial" });
  const open = async () => {
    sendStatus = 200; receive = () => R(200, { status: "partial" });
    answer = (m, u, b) => u.endsWith("/receipts") ? undefined : u.startsWith("/statuses") ? R(200, { items: [{ key: "w", name: "Waiting", color: "#000" }] })
      : u.startsWith("/inventory/serials/check") ? R(200, { items: (b?.serials || []).map(() => ({ status: "ok" })) })
      : u.endsWith("/receive") ? receive() : u.endsWith("/send") ? R(sendStatus, sendStatus < 400 ? { status: "sent", message: "Sent to the supplier." } : { detail: "down" })
      : u.startsWith("/inventory/po/o") ? R(200, m === "GET" ? PO : {}) : undefined;
    render(<PODrawer poId="o" onClose={none} onChanged={none} />);
    fireEvent.change(await screen.findByLabelText("Receive now: Screen"), { target: { value: "2" } });
    await userEvent.type(screen.getByLabelText("Scan or type a serial or IMEI"), "IMEI1{Enter}");
    await screen.findByText("IMEI1");
  };
  const stays = async () => {
    await act(() => new Promise<void>((r) => setTimeout(r, 60)));
    expect(screen.getByLabelText("Receive now: Screen")).toHaveValue(2);
    expect(screen.getByText("IMEI1")).toBeInTheDocument();
  };
  it("keeps what was typed after saving the invoice total", async () => {
    await open();
    fireEvent.change(screen.getByPlaceholderText("What they billed"), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Supplier invoice saved"); await stays();
  });
  it("keeps it after attaching a file", async () => {
    await open();
    fireEvent.change(document.querySelector("input[type=file]")!, { target: { files: [new File(["x"], "a.pdf", { type: "application/pdf" })] } });
    await screen.findByText("Invoice attached"); await stays();
  });
  it("keeps it after changing the stage and after sending", async () => {
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Change stage" }));
    await userEvent.click(await screen.findByRole("button", { name: "Waiting" }));
    await waitFor(() => expect(sent("POST", "/workflow")).toHaveLength(1)); await stays();
    await userEvent.click(screen.getByRole("button", { name: /Send to supplier/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Email" }));
    await screen.findByText("Sent to the supplier."); await stays();
  });
  it("sends once: a try after a lost reply carries the same key, a new message a new one", async () => {
    await open();
    const send = async () => { await userEvent.click(screen.getByRole("button", { name: /Send to supplier/ })); await userEvent.click(await screen.findByRole("button", { name: "Email" })); };
    sendStatus = 500; await send(); await screen.findByRole("alert");
    sendStatus = 200; await send(); await screen.findByText("Sent to the supplier.");
    await send(); await waitFor(() => expect(sent("POST", "/send")).toHaveLength(3));
    const [a, b, c] = sent("POST", "/send").map((x) => x.key);
    expect(a).toBeTruthy(); expect(b).toBe(a); expect(c).not.toBe(a);
  });
  it("a delivery that may already be in says so in plain words and keeps what was typed", async () => {
    await open();
    receive = () => R(422, LOST);
    await act(() => new Promise<void>((r) => setTimeout(r, 400)));        // the serial has been checked
    fireEvent.click(await screen.findByRole("button", { name: /^Receive \d/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/may already be received/);
    expect(document.body.textContent).not.toMatch(/Idempotency/);
    await stays();
  });
});

describe("a new purchase order", () => {
  const fill = async () => {
    answer = (m, u) => u.startsWith("/catalog/products") ? R(200, { items: [{ id: "x", name: "Screen", cost_price: 10 }] }) : undefined;
    render(<NewPODrawer onClose={none} onCreated={none} />);
    await screen.findByRole("option", { name: "Acme" }); await screen.findByRole("option", { name: "Screen" });
    fireEvent.change(screen.getByLabelText("Supplier"), { target: { value: "s" } });
    fireEvent.change(screen.getByLabelText("Product, line 1"), { target: { value: "x" } });
  };
  const qty = () => screen.getByLabelText("Quantity, line 1");
  it("keeps the text while it is typed, takes a half, and checks it on save", async () => {
    await fill();
    await userEvent.clear(qty()); await userEvent.type(qty(), "5"); expect(qty()).toHaveValue("5");
    await userEvent.clear(qty());
    fireEvent.click(screen.getByRole("button", { name: "Create and order" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/quantity of Screen/i);
    expect(sent("POST", "/inventory/po")).toHaveLength(0);
    await userEvent.type(qty(), "0.5"); expect(qty()).toHaveValue("0.5");
    fireEvent.click(screen.getByRole("button", { name: "Create and order" }));
    await waitFor(() => expect(sent("POST", "/inventory/po")).toHaveLength(1));
    expect(sent("POST", "/inventory/po")[0].b.lines[0].qty_ordered).toBe(0.5);
  });
  it("after a lost reply says it may be saved, links to the list, keeps the form, and can still be saved", async () => {
    await fill();
    const before = answer;
    let lost = true;
    answer = (m, u, b) => m === "POST" && u === "/inventory/po" && lost ? R(422, LOST) : before(m, u, b);
    fireEvent.click(screen.getByRole("button", { name: "Create and order" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/may already be saved/);
    const link = screen.getByRole("link", { name: "Open purchase orders" });
    expect(link).toHaveAttribute("href", "/inventory?tab=purchase-orders"); expect(link).toHaveAttribute("target", "_blank");
    expect(screen.getByLabelText("Product, line 1")).toHaveValue("x");
    lost = false;
    fireEvent.click(screen.getByRole("button", { name: "Create and order" }));
    await waitFor(() => expect(sent("POST", "/inventory/po")).toHaveLength(2));
    const [a, b] = sent("POST", "/inventory/po"); expect(b.key).not.toBe(a.key);
  });
});

it.each([["transfer", "Create transfer", "Open transfers", "transfers"], ["write-off", "Write off", "Open write-offs", "write-offs"]] as const)(
  "a %s whose reply was lost says so in plain words", async (kind, button, link, tab) => {
    answer = (m) => m === "POST" ? R(422, LOST) : undefined;
    render(<StockDocForm kind={kind} products={[{ id: "x", name: "Screen" }]} preselected={["x"]} onClose={none} onDone={none} />);
    await screen.findAllByRole("option", { name: "Annex" });
    fireEvent.click(screen.getByRole("button", { name: button }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/may already be saved/);
    expect(screen.getByRole("link", { name: link })).toHaveAttribute("href", `/inventory?tab=${tab}`);
    expect(screen.getByLabelText("Product 1")).toHaveValue("x");
  });

it("a return to a supplier whose reply was lost says so, and a serialized product found by search asks for its units", async () => {
  answer = (m, u) => m === "POST" ? R(422, LOST) : u.startsWith("/catalog/products") ? R(200, { items: [PHONE, { id: "x", name: "Screen" }] }) : undefined;
  render(<SupplierReturnModal products={[]} preselected={[]} onClose={none} onDone={none} />);
  await screen.findByRole("option", { name: "Acme" }); await screen.findByRole("option", { name: "Phone" });
  fireEvent.change(screen.getByLabelText("Supplier"), { target: { value: "s" } });
  fireEvent.change(screen.getByLabelText("Product 1"), { target: { value: "p" } });
  expect(await screen.findByLabelText("IMEI or serial for Phone")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Product 1"), { target: { value: "x" } });
  fireEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/may already be saved/);
  expect(screen.getByRole("link", { name: "Open returns" })).toHaveAttribute("href", "/inventory?tab=returns");
});

describe("a stock take", () => {
  const sheet = { id: "s", status: "draft", kind: "full", blind: false, by_bin: false, items: [{ id: "l", part_id: "x", part_name: "Screen", system_qty: 5, counted_qty: null, variance: null }], summary: {} };
  it("clears the box at once, counts quick scans one after another, and names the one that failed", async () => {
    let go: any;
    answer = (_m, u, b) => u.includes("/scan") ? (b.code === "111" ? new Promise((r) => { go = () => r(R(200, { part_name: "Screen", counted_qty: 1 })); })
      : b.code === "222" ? R(404, { detail: "No product has this code" }) : R(200, { part_name: "Screen", counted_qty: 2 })) : u.includes("/lines") ? R(200, sheet) : undefined;
    render(<StocktakeDrawer id="s" onClose={none} onDone={none} />);
    const box = await screen.findByLabelText("Code to count");
    await userEvent.type(box, "111{Enter}"); expect(box).toHaveValue("");
    await userEvent.type(box, "222{Enter}"); await userEvent.type(box, "333{Enter}"); await userEvent.type(box, "444{Enter}");
    expect(sent("POST", "/scan").map((c) => c.b.code)).toEqual(["111"]);      // one after another
    go();
    await waitFor(() => expect(sent("POST", "/scan").map((c) => c.b.code)).toEqual(["111", "222", "333", "444"]));
    expect(await screen.findByRole("alert")).toHaveTextContent(/222.*No product has this code/);
  });
  it("keeps a typed number that couldn't be saved", async () => {
    answer = (m, u) => m === "PATCH" ? R(500, { detail: "down" }) : u.includes("/lines") ? R(200, sheet) : undefined;
    render(<StocktakeDrawer id="s" onClose={none} onDone={none} />);
    const box = await screen.findByLabelText("Counted Screen");
    fireEvent.change(box, { target: { value: "7" } }); fireEvent.blur(box);
    await screen.findByRole("alert");
    await act(() => new Promise<void>((r) => setTimeout(r, 60)));
    expect(screen.getByLabelText("Counted Screen")).toHaveValue(7);
  });
});

it("undoing a write-off of a deleted warehouse offers the location's own one", async () => {
  const doc = { id: "w1", number: "WO-7", status: "posted", lines: [{ id: "x1", part_id: "x", part_name: "Screen", qty: 2 }] };
  const gone = { message: "“Back room” was deleted, so this stock can't go back there. It can go to “Main stock” at Main instead.", code: "warehouse_deleted", into: "w9", into_name: "Main stock" };
  answer = (m, u) => m === "DELETE" ? (u.includes("into=w9") ? R(200, { ok: true }) : R(409, { detail: gone })) : u.startsWith("/stock-docs/write-offs/w1") ? R(200, doc) : undefined;
  const closed = vi.fn();
  render(<DocDrawer kind="write-off" id="w1" onClose={closed} onChanged={none} />);
  fireEvent.click(await screen.findByRole("button", { name: "Undo write-off" }));
  await waitFor(() => expect(closed).toHaveBeenCalled());
  expect(asked.at(-1)).toMatch(/Back room.*Main stock/s);
  expect(sent("DELETE", "/w1").map((c) => c.u)).toEqual(["/stock-docs/write-offs/w1", "/stock-docs/write-offs/w1?into=w9"]);
});

describe("receiving a purchase order", () => {
  const PO = { id: "o", po_number: "PO-1", status: "ordered", supplier: { name: "Acme" }, location_id: "a", total: 90, charges: [],
    lines: [{ id: "l", part_id: "q", part: "Screen", qty_ordered: 9, qty_received: 0, unit_cost: 10 }], approval: { limit: 100, over: false, needs: false, pending: false, can_approve: false } };
  const open = async () => { render(<PODrawer poId="o" parts={[]} onClose={none} onChanged={none} />);
    const box = await screen.findByLabelText("Scan to receive");
    fireEvent.change(screen.getByLabelText("Receive now: Screen"), { target: { value: "0" } });      // it starts at all that is to come
    return box; };
  const scan = (box: HTMLElement, code: string) => { fireEvent.change(box, { target: { value: code } }); fireEvent.keyDown(box, { key: "Enter" }); };
  it("keeps each scan the server didn't answer, and won't receive without them unseen", async () => {
    let up = false;
    answer = (_m, u) => u.startsWith("/scan/resolve") ? (up ? R(200, { type: "product", id: "q" }) : R(500, { detail: "down" })) : u === "/inventory/po/o" ? R(200, PO) : undefined;
    const box = await open();
    scan(box, "111"); scan(box, "111");
    expect(await screen.findAllByRole("button", { name: "Try 111 again" })).toHaveLength(2);
    up = true; scan(box, "111");
    fireEvent.click(await screen.findByRole("button", { name: "Receive 1" }));
    expect(await screen.findByText(/Some scans weren't added/)).toBeInTheDocument();
    expect(sent("POST", "/receive")).toHaveLength(0);
    fireEvent.click(screen.getAllByRole("button", { name: "Try 111 again" })[0]);
    await screen.findByRole("button", { name: "Receive 2" });
    expect(screen.getAllByRole("button", { name: "Try 111 again" })).toHaveLength(1);
  });
  it("keeps what was typed when the delivery goes over the limit, and says it waits for approval", async () => {
    let po: any = PO;
    answer = (_m, u) => u.startsWith("/scan/resolve") ? R(200, { type: "product", id: "q" })
      : u.endsWith("/receive") ? (po = { ...PO, approval: { ...PO.approval, pending: true, on_receipt: 9090 } }, R(403, { detail: "It's been sent for approval." }))
      : u === "/inventory/po/o" ? R(200, po) : undefined;
    scan(await open(), "111");
    const freight = await screen.findByLabelText(/Shipping on this delivery/);
    fireEvent.change(freight, { target: { value: "9000" } });
    fireEvent.click(await screen.findByRole("button", { name: "Receive 1" }));
    expect(await screen.findByText(/What arrived takes this order to \$9,090, over the \$100 approval limit/)).toBeInTheDocument();
    expect(freight).toHaveValue(9000);
    expect(screen.getByRole("button", { name: "Receive 1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
  it("fills in the shipping typed with the request, and sends it or what it was changed to", async () => {
    answer = (m, u) => m === "GET" && u === "/inventory/po/o" ? R(200, { ...PO, approval: { ...PO.approval, pending: true, on_receipt: 9090, freight: 9000, can_approve: true } })
      : u.startsWith("/scan/resolve") ? R(200, { type: "product", id: "q" })
      : u.endsWith("/receive") ? R(403, { detail: "Not yet." }) : undefined;
    scan(await open(), "111");
    const freight = await screen.findByLabelText(/Shipping on this delivery/);
    await waitFor(() => expect(freight).toHaveValue(9000));
    expect(screen.getByText("From the request")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /^Receive \d/ }));
    await waitFor(() => expect(sent("POST", "/receive")).toHaveLength(1));
    expect(sent("POST", "/receive")[0].b.shipment_freight).toBe(9000);
    await screen.findByText("Not yet.");
    fireEvent.change(freight, { target: { value: "" } });
    fireEvent.click(await screen.findByRole("button", { name: /^Receive \d/ }));
    await waitFor(() => expect(sent("POST", "/receive")).toHaveLength(2));
    expect(sent("POST", "/receive")[1].b.shipment_freight).toBe(0);
  });
  it("says a placed order waits for approval before it can be sent", async () => {
    let po: any = PO;
    const over = { ...PO, total: 450, supplier_email: "a@b.test", approval: { ...PO.approval, over: true, pending: true, delivery: false, on_receipt: null } };
    answer = (_m, u) => u.endsWith("/send") ? (po = over, R(403, { detail: "It's been sent for approval." })) : u === "/inventory/po/o" ? R(200, po) : undefined;
    await open();
    fireEvent.click(screen.getByRole("button", { name: /Send to supplier/ }));
    fireEvent.click((await screen.findAllByText("Email"))[0]);
    expect(await screen.findByText(/This order is \$450, over the \$100 approval limit/)).toHaveTextContent("It can be sent to the supplier once it is approved.");
    expect(screen.queryByText(/What arrived/)).toBeNull();
  });
  it("lets an approver approve or decline it there", async () => {
    answer = (m, u) => m === "GET" && u === "/inventory/po/o" ? R(200, { ...PO, approval: { ...PO.approval, pending: true, on_receipt: 9090, can_approve: true } }) : undefined;
    await open();
    expect(screen.getByRole("button", { name: "Decline" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(sent("POST", "/approve")).toHaveLength(1));
  });
});
