// A customer's own item is bought from them: the form asks the price and how it's paid before it goes into stock.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const post = vi.fn();
vi.mock("../../api/client", async (orig) => ({ ...(await orig() as any), api: {
  get: async (u: string) => u.startsWith("/assets") ? { items: [
    { id: "a1", brand: "Apple", model: "iPhone 13", serial: "S1", owner_type: "client", client_id: "c1", owner_name: "Sam" },
    { id: "a2", brand: "Apple", model: "iPad", serial: "S2", owner_type: "company", owner_name: "Company" }] }
    : u.startsWith("/staff/locations") ? { items: [{ id: "l1", name: "Main" }] }
    : u.startsWith("/cash/accounts") ? { items: [{ id: "t1", name: "Till" }] } : { items: [] },
  post: (...a: any[]) => post(...a) } }));
import { ConversionModal } from "./InventoryHub";

beforeEach(() => post.mockReset().mockResolvedValue({ ok: true }));
const pick = async (id: string) => {
  render(<ConversionModal onClose={() => {}} onDone={() => {}} />);
  await screen.findByRole("option", { name: /iPhone 13/ });
  fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: id } });
};
const convert = () => fireEvent.click(screen.getByRole("button", { name: "Convert" }));

describe("Convert asset → product", () => {
  it("won't take a customer's item without a price and a way to pay", async () => {
    await pick("a1");
    convert();
    expect(await screen.findByText(/Enter the price you pay Sam/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Price you pay"), { target: { value: "150" } });
    convert();
    expect(await screen.findByText(/Choose how Sam is paid/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    fireEvent.change(await screen.findByLabelText("Pay from"), { target: { value: "t1" } });
    convert();
    await waitFor(() => expect(post).toHaveBeenCalledWith("/conversions/asset-to-product",
      expect.objectContaining({ device_id: "a1", cost_price: 150, pay_account_id: "t1", create_stock_unit: true, location_id: "l1" })));
  });
  it("sends no cashbox when it goes on their balance, and 0 needs no payment", async () => {
    await pick("a1");
    fireEvent.change(screen.getByLabelText("Price you pay"), { target: { value: "0" } });
    expect(screen.queryByLabelText("Pay from")).not.toBeInTheDocument();
    convert();
    await waitFor(() => expect(post.mock.calls[0][1]).toMatchObject({ cost_price: 0, pay_account_id: null }));
  });
  it("asks nothing extra for the shop's own item", async () => {
    await pick("a2");
    expect(screen.getByLabelText("Cost")).toBeInTheDocument();
    convert();
    await waitFor(() => expect(post.mock.calls[0][1]).toMatchObject({ cost_price: null, pay_account_id: null, create_stock_unit: false }));
  });
});
