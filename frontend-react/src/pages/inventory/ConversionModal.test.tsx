import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ConversionModal from "./ConversionModal";
import PostingDrawer from "./PostingDrawer";

const get = vi.fn(), post = vi.fn(), del = vi.fn();
vi.mock("../../api/client", () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a), del: (...a: any[]) => del(...a) } }));
vi.mock("../../lib/dialog", () => ({ confirmDialog: () => Promise.resolve(true) }));
vi.mock("../../lib/useTerminology", () => ({ useTerminology: () => ({ asset: "Device", assets: "Devices" }) }));
vi.mock("../../components/TeklySelect", () => ({ default: (p: any) => <select {...p} /> }));

const POSTING = { id: "p1", number: "POST-00007", status: "posted", supplier: "Acme", total: 100, used: [] as string[],
  lines: [{ id: "l1", part_name: "Battery", qty: 10, unit_cost: 10 }] };
let posting = POSTING;

beforeEach(() => {
  posting = POSTING;
  post.mockReset().mockResolvedValue({}); del.mockReset().mockResolvedValue({ check_prices: ["Battery"] });
  get.mockReset().mockImplementation((u: string) => Promise.resolve(
    u.startsWith("/assets") ? { items: [
      { id: "a1", brand: "Acme", model: "X1", owner_type: "client", client_id: "c1" },
      { id: "a2", brand: "Shop", model: "Van", owner_type: "company", purchase_price: 40 },
      { id: "a3", brand: "Old", model: "One", owner_type: "company", converted_to_part_id: "p" }] }
      : u.startsWith("/staff") ? { items: [{ id: "loc", name: "Main" }] }
      : u.startsWith("/cash") ? { items: [{ id: "till", name: "Front till" }] } : posting));
});
afterEach(cleanup);
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("Convert asset to product", () => {
  it("asks what a customer was paid and from where", async () => {
    const done = vi.fn();
    render(<ConversionModal onClose={() => {}} onDone={done} />);
    await screen.findByText("Acme X1");
    expect(get).toHaveBeenCalledWith(expect.stringContaining("state=active"));
    expect(screen.queryByText("Old One")).toBeNull();
    set("Asset to convert", "a1");
    fireEvent.click(screen.getByText("Convert"));
    expect(screen.getByRole("alert").textContent).toContain("Enter what you paid the customer");
    set("Paid to customer", "80");
    fireEvent.click(screen.getByText("Convert"));
    expect(screen.getByRole("alert").textContent).toContain("Choose where the money came from");
    expect(post).not.toHaveBeenCalled();
    set("Paid from", "till");
    fireEvent.click(screen.getByText("Convert"));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ device_id: "a1", cost_price: 80, account_id: "till", to_credit: false, location_id: "loc" });
  });

  it("can owe it to them as credit, and asks nothing for the shop's own item", async () => {
    render(<ConversionModal onClose={() => {}} onDone={() => {}} />);
    await screen.findByText("Acme X1");
    set("Asset to convert", "a1"); set("Paid to customer", "80"); set("Paid from", "credit");
    fireEvent.click(screen.getByText("Convert"));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ account_id: null, to_credit: true });
    set("Asset to convert", "a2");
    expect((screen.getByLabelText("Cost") as HTMLInputElement).value).toBe("40");
    expect(screen.queryByLabelText("Paid from")).toBeNull();
  });
});

describe("Stock posting", () => {
  it("is undone, and says which selling price to check", async () => {
    const changed = vi.fn();
    render(<PostingDrawer id="p1" onClose={() => {}} onChanged={changed} />);
    fireEvent.click(await screen.findByText("Undo posting"));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(del).toHaveBeenCalledWith("/inventory/postings/p1");
    expect((await screen.findByRole("status")).textContent).toContain("selling price of Battery");
  });

  it("says why it can't be undone once some of it was used", async () => {
    posting = { ...POSTING, used: ["Battery"] };
    render(<PostingDrawer id="p1" onClose={() => {}} onChanged={() => {}} />);
    expect(await screen.findByText(/some of Battery was already used/)).toBeTruthy();
    expect(screen.queryByText("Undo posting")).toBeNull();
  });
});
