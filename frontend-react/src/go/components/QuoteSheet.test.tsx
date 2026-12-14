// Typing a price at the counter: "1,500" is fifteen hundred, "12,50" is twelve fifty, and anything
// that can't be read exactly keeps the Add button off instead of saving a different amount.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", currency: "$" }, can: () => false }) }));
import QuoteSheet from "./QuoteSheet";

beforeEach(() => vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, headers: new Headers(), json: async () => [] }))));
afterEach(() => vi.unstubAllGlobals());

async function typePrice(price: string) {
  const onAdd = vi.fn();
  render(<QuoteSheet open onClose={() => {}} onAdd={onAdd} />);
  await userEvent.type(screen.getByLabelText("Description"), "Screen");
  await userEvent.type(screen.getByLabelText("Price"), price);
  return { onAdd, add: screen.getByRole("button", { name: "Add" }) };
}

describe("QuoteSheet typed price", () => {
  it.each([["1,500", 1500], ["12,50", 12.5], ["1500", 1500], ["99.99", 99.99]])("reads %s as %s", async (typed, amount) => {
    const { onAdd, add } = await typePrice(typed);
    await userEvent.click(add);
    expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ kind: "custom", unit_price: amount }));
  });

  it.each(["1.500", "1,5000", "12abc"])("refuses %s", async (typed) => {
    const { add } = await typePrice(typed);
    expect(add).toBeDisabled();
  });
});
