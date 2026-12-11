// P2-06: a product merge can't be undone, so the dialog previews it (stock per place, what moves,
// conflicts) before anything runs, and refuses with the reason when the server says it can't merge.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: () => null, default: ({ children }: any) => <div>{children}</div> }));
const post = vi.fn();
vi.mock("../../api/client", async (orig) => {
  const real: any = await orig();
  return { ...real, api: { get: vi.fn(), post: (...a: any[]) => post(...a), put: vi.fn(), patch: vi.fn(), del: vi.fn() } };
});

import MergeProductsDialog, { moveLines } from "./MergeProductsDialog";

const PRODUCTS = [{ id: "a", name: "Screen", sku: "SCR-1" }, { id: "b", name: "Screen (old)", sku: "SCR-OLD" }];
const preview = (over: any = {}) => ({
  target: { id: "a", name: "Screen" }, sources: [{ id: "b", name: "Screen (old)" }],
  stock: [{ location_id: "l1", warehouse_id: null, place: "Main", target_qty: 2, moving_qty: 3, after_qty: 5 },
          { location_id: "l2", warehouse_id: null, place: "Branch B", target_qty: 0, moving_qty: 4, after_qty: 4 }],
  stock_total_before: 9, stock_total_after: 9,
  moves: { job_lines: 1, sale_lines: 2, po_lines: 0, serials: 0, prices: 1, barcodes: 1 },
  kept_on_source: { closed_po_lines: 0 }, barcodes: ["4006381333931"],
  conflicts: [{ field: "sell_price", label: "Sell price", kept: 99, sources: [{ id: "b", name: "Screen (old)", value: 89 }] }],
  fills: [], blocking: [], can_merge: true, ...over,
});

describe("Merge products dialog", () => {
  beforeEach(() => post.mockReset());

  it("shows what moves and what differs, then merges on confirm", async () => {
    post.mockImplementation((url: unknown) => Promise.resolve(String(url).endsWith("/preview") ? preview() : { ok: true }));
    const onMerged = vi.fn();
    render(<MergeProductsDialog products={PRODUCTS} onClose={() => {}} onMerged={onMerged} />);
    const stock = await screen.findByTestId("merge-stock");
    expect(stock.textContent).toContain("Branch B");
    expect(screen.getByText("Total on hand stays 9.")).toBeTruthy();
    expect(screen.getByText("2 sale lines")).toBeTruthy();
    expect(screen.getByTestId("merge-conflicts").textContent).toContain("Screen (old): 89 (not used)");
    expect(post).toHaveBeenCalledTimes(1);                    // only the preview so far
    await userEvent.click(screen.getByRole("button", { name: /Merge into Screen/ }));
    await waitFor(() => expect(onMerged).toHaveBeenCalledWith("Screen", 1));
    expect(post.mock.calls[1]).toEqual(["/inventory/parts/merge", { target_id: "a", source_ids: ["b"] }]);
  });

  it("picking the other product to keep previews again the other way round", async () => {
    post.mockImplementation(() => Promise.resolve(preview()));
    render(<MergeProductsDialog products={PRODUCTS} onClose={() => {}} onMerged={() => {}} />);
    await screen.findByTestId("merge-stock");
    await userEvent.click(screen.getAllByRole("radio")[1]);
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1]).toEqual({ target_id: "b", source_ids: ["a"] });
  });

  it("a blocking reason greys out the merge and says why", async () => {
    post.mockImplementation(() => Promise.resolve(preview({ can_merge: false, blocking: ["Screen (old): counted in a different unit."] })));
    render(<MergeProductsDialog products={PRODUCTS} onClose={() => {}} onMerged={() => {}} />);
    expect((await screen.findByTestId("merge-blocking")).textContent).toContain("different unit");
    expect((screen.getByRole("button", { name: /Merge into/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("lists only what actually moves", () => {
    expect(moveLines({ job_lines: 0, serials: 3, prices: 1 })).toEqual(["3 serial numbers", "1 price-list price"]);
  });
});
