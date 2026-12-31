// The shared bin picker: one bin is shown, several get a box each, a short bin says so.
import { describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("./Shell", () => ({ M: () => null }));
import BinPicker, { BinSelect } from "./BinPicker";
import { fitPicks, pickedQty, type BinPick, type HeldBin } from "../lib/stockBins";

const S1 = { bin_id: "s1", bin: "Shelf 1", available: 5 }, S2 = { bin_id: "s2", bin: "Shelf 2", available: 2 };
let last: BinPick[] = [];
function Host({ held, start = 1, folded }: { held: HeldBin[]; start?: number; folded?: boolean }) {
  const [picks, setPicks] = useState(() => fitPicks(undefined, held, start));
  const [qty, setQty] = useState(start);
  return <BinPicker held={held} picks={picks} qty={qty} label="Screen" folded={folded}
    onChange={(p) => { last = p; setPicks(p); setQty(pickedQty(p)); }} />;
}

describe("BinPicker", () => {
  it("one bin: names it, with nothing to fill in", () => {
    render(<Host held={[S1]} />);
    expect(screen.getByText("Shelf 1")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).toBeNull();
  });
  it("several bins: a box each, prefilled, and the total follows", () => {
    render(<Host held={[S1, S2]} start={2} />);
    expect(screen.getByLabelText("Screen from Shelf 1")).toHaveValue(2);
    fireEvent.change(screen.getByLabelText("Screen from Shelf 2"), { target: { value: "1" } });
    expect(last).toEqual([{ bin_id: "s1", qty: 2 }, { bin_id: "s2", qty: 1 }]);
    expect(screen.getByRole("group", { name: "Bins for Screen" })).toHaveTextContent("Taking 3 of 7");
  });
  it("Add all takes everything", async () => {
    render(<Host held={[S1, S2]} />);
    await userEvent.click(screen.getByRole("button", { name: "Add all" }));
    expect(last).toEqual([{ bin_id: "s1", qty: 5 }, { bin_id: "s2", qty: 2 }]);
  });
  it("too many from a bin says how many are there", () => {
    render(<Host held={[S1, S2]} />);
    fireEvent.change(screen.getByLabelText("Screen from Shelf 2"), { target: { value: "3" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Only 2 in Shelf 2, not 3.");
  });
  it("short: offers the rest from another bin, and opens by itself at the till", async () => {
    let picks: BinPick[] = [];
    render(<BinPicker folded held={[{ ...S1, available: 1 }, S2]} picks={[{ bin_id: "s1", qty: 3 }]} qty={3} label="Screen" onChange={(p) => { picks = p; }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Only 1 in Shelf 1, not 3.");
    expect(screen.getByLabelText("Screen from Shelf 2")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Take 2 from Shelf 2" }));
    expect(picks).toEqual([{ bin_id: "s1", qty: 1 }, { bin_id: "s2", qty: 2 }]);
  });
  it("at the till the reason is scrolled into view", () => {
    const seen = vi.fn(); Element.prototype.scrollIntoView = seen;
    render(<BinPicker folded held={[S1, S2]} picks={[{ bin_id: "s2", qty: 9 }]} qty={9} label="Screen" onChange={() => {}} />);
    expect(seen).toHaveBeenCalledWith({ block: "nearest" });
  });
  it("a fixed quantity: says when the bins add up to more, and offers no Add all", () => {
    render(<BinPicker fixed held={[S1, S2]} picks={[{ bin_id: "s1", qty: 3 }]} qty={2} label="Screen" onChange={() => {}} />);
    expect(screen.getByRole("alert")).toHaveTextContent("That's 1 more than the 2 on this line.");
    expect(screen.queryByRole("button", { name: "Add all" })).toBeNull();
  });
  it("folded: stock outside a bin reads as a sentence", () => {
    render(<BinPicker folded held={[{ bin_id: null, available: 3 }, S1]} picks={[{ bin_id: null, qty: 1 }]} qty={1} label="Screen" onChange={() => {}} />);
    expect(screen.getByText("outside a bin").parentElement).toHaveTextContent("From outside a bin");
  });
  it("short everywhere: offers nothing", () => {
    render(<BinPicker held={[S1, S2]} picks={[{ bin_id: "s1", qty: 9 }]} qty={9} label="Screen" onChange={() => {}} />);
    expect(screen.queryByRole("button", { name: /^Take/ })).toBeNull();
  });
  it("keeps what is typed on the way to a small number", () => {
    render(<Host held={[S1, S2]} />);
    const box = screen.getByLabelText("Screen from Shelf 2");
    for (const [typed, n] of [["0", 0], ["0.0", 0], ["0.05", 0.05]] as const) {
      fireEvent.change(box, { target: { value: typed } });
      expect((box as HTMLInputElement).value).toBe(typed);
      expect(last.find((p) => p.bin_id === "s2")?.qty || 0).toBe(n);
    }
    fireEvent.change(box, { target: { value: "0" } }); fireEvent.blur(box);
    expect((box as HTMLInputElement).value).toBe("");
  });
  it("a product in whole pieces steps by 1 and refuses half of one", () => {
    render(<Host held={[{ ...S1, whole: true }, { ...S2, whole: true }]} />);
    const box = screen.getByLabelText("Screen from Shelf 2");
    expect(box).toHaveAttribute("step", "1");
    fireEvent.change(box, { target: { value: "0.5" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Whole pieces only, not 0.5.");
  });
  it("folded: shows the bin and opens on Change", async () => {
    render(<Host held={[S1, S2]} folded />);
    expect(screen.queryByRole("spinbutton")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getAllByRole("spinbutton")).toHaveLength(2);
  });
});

it("BinSelect starts on the default bin, or on what the caller says happens by itself", () => {
  const bins = [{ id: "s1", name: "Shelf 1", is_default: true }, { id: "s2", name: "Shelf 2" }];
  const { rerender } = render(<BinSelect bins={bins} value="" onChange={() => {}} aria-label="Bin" />);
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Shelf 1 (default)", "Shelf 2"]);
  rerender(<BinSelect bins={bins} value="s1" onChange={() => {}} aria-label="Bin" />);
  expect(screen.getByLabelText("Bin")).toHaveDisplayValue("Shelf 1 (default)");
  rerender(<BinSelect bins={bins} value="" onChange={() => {}} aria-label="Bin" auto="Shelf 2 (sold from here)" />);
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Shelf 2 (sold from here)", "Shelf 1", "Shelf 2"]);
});
