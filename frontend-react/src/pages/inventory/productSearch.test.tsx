// The product field of a form when the server doesn't answer: an error is never "nothing matches".
import { afterEach, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/TeklySelect", async (real) => {
  const { default: Select } = await real<{ default: any }>();
  return { default: (p: any) => <Select {...p} forcePanel /> };      // the real panel, not the tests' native select
});

import { ProductSelect, useProducts } from "./products";

let up = true, many = false, asked: string[] = [];
const items = [{ id: "a", name: "A case for 5901", sku: "C-1" }, { id: "b", name: "USB cable", sku: "U-1", barcode: "5901" }];
function server() {
  asked = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const q = new URL(url, "http://x").searchParams.get("search") || ""; asked.push(q);
    if (!up) throw new TypeError("Failed to fetch");
    const body = { items: q === "none" ? [] : many && !q ? Array.from({ length: 20 }, (_, i) => ({ id: `x${i}`, name: `Part 5901-${i}` })) : items };
    return { ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
}
afterEach(() => vi.unstubAllGlobals());
const picked = vi.fn();
function Form() { const pool = useProducts(); return <ProductSelect pool={pool} value="" onPick={picked} label="Product" />; }
const openIt = async () => { await userEvent.click(screen.getByRole("combobox", { name: "Product" })); };

it("says the search failed, and finds the product when it is tried again", async () => {
  up = false; server(); render(<Form />);
  await waitFor(() => expect(asked).toHaveLength(1));
  await openIt();
  const box = await screen.findByRole("textbox");                    // the first page never came: still a place to type
  expect(screen.getByText(/Couldn't search/)).toBeInTheDocument();
  await userEvent.type(box, "usb");
  await waitFor(() => expect(asked).toContain("usb"));
  expect(await screen.findByText(/Couldn't search/)).toBeInTheDocument();
  expect(screen.queryByText(/Nothing matches/)).toBeNull();
  up = true;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("option", { name: "USB cable (U-1)" })).toBeInTheDocument();
  await userEvent.clear(box); await userEvent.type(box, "none");
  expect(await screen.findByText(/Nothing matches/)).toBeInTheDocument();
});

it("loads the first products when the empty list is tried again", async () => {
  up = false; server(); render(<Form />);
  await waitFor(() => expect(asked).toHaveLength(1));
  await openIt(); await screen.findByText(/Couldn't search/);
  up = true;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("option", { name: "USB cable (U-1)" })).toBeInTheDocument();
  expect(screen.queryByText(/Couldn't search/)).toBeNull();
});

it("picks the product with the scanned code, however fast Enter comes", async () => {
  up = true; many = true; server(); picked.mockClear(); render(<Form />);
  await waitFor(() => expect(asked).toHaveLength(1));
  await openIt();
  await userEvent.type(await screen.findByRole("textbox"), "5901{Enter}");      // a scanner: no pause before Enter
  await waitFor(() => expect(picked).toHaveBeenCalled());
  expect(picked.mock.calls).toEqual([["b"]]);                       // not the case that only has the number in its name
});
