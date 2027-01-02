import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import TeklySelect from "./TeklySelect";

const hours = Array.from({ length: 24 }, (_, h) => h);

describe("TeklySelect (the Teckli dropdown panel)", () => {
  it("shows the chosen option, opens a panel and picks with a click", () => {
    const onChange = vi.fn();
    render(<TeklySelect forcePanel aria-label="Send at" value="7" onChange={onChange}>
      {hours.slice(0, 5).map((h) => <option key={h} value={h}>{h} AM</option>)}
      <option value="7">7 AM</option>
    </TeklySelect>);
    const btn = screen.getByRole("combobox", { name: "Send at" });
    expect(btn).toHaveTextContent("7 AM");
    fireEvent.click(btn);
    expect(screen.getByRole("option", { name: /7 AM/ })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("option", { name: /3 AM/ }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ target: { value: "3" } }));
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("adds a search box to long lists and keeps group headings", () => {
    render(<TeklySelect forcePanel aria-label="Time zone" value="Asia/Kolkata" onChange={() => {}}>
      <optgroup label="Asia">{["Asia/Kolkata", "Asia/Dubai", "Asia/Tokyo"].map((z) => <option key={z} value={z}>{z}</option>)}</optgroup>
      <optgroup label="Europe">{Array.from({ length: 12 }, (_, i) => `Europe/City${i}`).map((z) => <option key={z} value={z}>{z}</option>)}</optgroup>
    </TeklySelect>);
    fireEvent.click(screen.getByRole("combobox", { name: "Time zone" }));
    expect(screen.getByText("Asia")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Search the list" }), { target: { value: "dub" } });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    expect(screen.getByRole("option", { name: /Asia\/Dubai/ })).toBeInTheDocument();
  });

  it("works from the keyboard and skips disabled options", () => {
    const onChange = vi.fn();
    render(<TeklySelect forcePanel aria-label="Priority" value="0" onChange={onChange}>
      <option value="0">Normal</option><option value="1" disabled>High</option><option value="2">Urgent</option>
    </TeklySelect>);
    const btn = screen.getByRole("combobox", { name: "Priority" });
    fireEvent.keyDown(btn, { key: "ArrowDown" });
    fireEvent.keyDown(btn, { key: "ArrowDown" });
    fireEvent.keyDown(btn, { key: "Enter" });
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ target: { value: "2" } }));
  });

  it("does nothing when disabled", () => {
    render(<TeklySelect forcePanel aria-label="Locked" value="a" disabled onChange={() => {}}><option value="a">A</option></TeklySelect>);
    fireEvent.click(screen.getByRole("combobox", { name: "Locked" }));
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("asks the caller for matches when it holds only the first of many", () => {
    const onSearch = vi.fn(), onChange = vi.fn();
    const Many = ({ hits, searching }: { hits?: string[]; searching?: boolean }) => (
      <TeklySelect forcePanel aria-label="Product" value="p0" onChange={onChange} onSearch={onSearch} searching={searching} searchHint="Name, SKU or barcode">
        <option value="">Select…</option>
        {hits && <option value="p0" hidden>Part 0</option>}
        {(hits || Array.from({ length: 20 }, (_, i) => `Part ${i}`)).map((n) => <option key={n} value={n === "Part 0" ? "p0" : n}>{n}</option>)}
      </TeklySelect>);
    const view = render(<Many />);
    fireEvent.click(screen.getByRole("combobox", { name: "Product" }));
    fireEvent.change(screen.getByPlaceholderText("Name, SKU or barcode"), { target: { value: "5901" } });
    expect(onSearch).toHaveBeenLastCalledWith("5901");
    view.rerender(<Many searching />);
    expect(screen.getByText("Searching…")).toBeInTheDocument();
    view.rerender(<Many hits={["USB cable"]} />);                    // found by its barcode: its name doesn't say why
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["USB cable"]);
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ target: { value: "USB cable" } }));
    expect(onSearch).toHaveBeenLastCalledWith("");                   // closed: the full list again next time
    expect(screen.getByRole("combobox", { name: "Product" })).toHaveTextContent("Part 0");
  });

  it("keeps an Enter that comes before the answer, and picks once it is here", () => {
    const onChange = vi.fn();
    const Scanned = ({ hits, searching, failed }: { hits: string[]; searching?: boolean; failed?: boolean }) => (
      <TeklySelect forcePanel aria-label="Product" value="" onChange={onChange} onSearch={() => {}} searching={searching} searchFailed={failed} searchHint="Name, SKU or barcode">
        <option value="">Select…</option>{hits.map((n) => <option key={n} value={n}>{n}</option>)}
      </TeklySelect>);
    const first = Array.from({ length: 20 }, (_, i) => `Part 59 ${i}`);
    const view = render(<Scanned hits={first} />);
    const scan = () => {
      fireEvent.click(screen.getByRole("combobox", { name: "Product" }));
      fireEvent.change(screen.getByRole("textbox"), { target: { value: "59" } });
      view.rerender(<Scanned hits={first} searching />);
      fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
      expect(onChange).not.toHaveBeenCalled();                     // not one of the first few that happens to match
    };
    scan();
    view.rerender(<Scanned hits={[]} failed />);                     // no answer: nothing is picked, and it says so
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't search. Try again");
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
    view.rerender(<Scanned hits={first} />);
    scan();
    view.rerender(<Scanned hits={["USB cable"]} />);
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ target: { value: "USB cable" } }));
  });
});
