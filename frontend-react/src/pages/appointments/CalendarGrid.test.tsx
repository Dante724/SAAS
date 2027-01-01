// The appointment calendar: where a drop lands, who can be moved, and visits that overlap.
import { describe, expect, it, vi } from "vitest";
import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import CalendarGrid, { dropMinute, lanes, type Visit } from "./CalendarGrid";

const v = (id: string, hm: string, more: Partial<Visit> = {}): Visit => ({ id, client_name: id, scheduled_for: `2030-01-02T${hm}:00`, duration_min: 60, status: "booked", ...more });

describe("dropMinute", () => {
  it("lands on the quarter hour, inside the day", () => {
    expect(dropMinute(0, 9, 16)).toBe(540);
    expect(dropMinute(64 + 15, 9, 16)).toBe(615);
    expect(dropMinute(-50, 9, 16)).toBe(540);
    expect(dropMinute(9999, 9, 16)).toBe(17 * 60 - 15);
  });
  it("keeps an odd time when the card is only moved sideways", () => {
    const y = (70 / 60) * 64;       // a 10:10 visit on a day that starts at 9
    expect(dropMinute(y, 9, 16, 610)).toBe(610);
    expect(dropMinute(y + 16, 9, 16, 610)).toBe(630);
  });
});
describe("lanes", () => {
  it("puts overlapping visits side by side and leaves the others full width", () => {
    const at = lanes([v("a", "10:00"), v("b", "10:30"), v("c", "13:00")]);
    expect(at.get("a")).toEqual({ lane: 0, of: 2 });
    expect(at.get("b")).toEqual({ lane: 1, of: 2 });
    expect(at.get("c")).toEqual({ lane: 0, of: 1 });
  });
});
describe("CalendarGrid", () => {
  const at = (type: "dragStart" | "dragOver" | "drop", el: Element, clientY: number) => {
    const e = createEvent[type](el); Object.defineProperty(e, "clientY", { value: clientY }); fireEvent(el, e);
  };
  it("tells the page the column and the time of a drop", () => {
    const onMove = vi.fn(), a = v("Ann", "10:00");
    const { container } = render(<CalendarGrid label="Day" hours={[9, 10, 11, 12]} movable={() => true} onOpen={() => {}} onMove={onMove}
      columns={[{ id: "", title: "Unassigned", visits: [a] }, { id: "e1", title: "Priya", visits: [] }]} />);
    const to = container.querySelector('[data-column="e1"]')!;
    at("dragStart", screen.getByRole("button", { name: /Ann/ }), 0); at("dragOver", to, 128); at("drop", to, 128);
    expect(onMove).toHaveBeenCalledWith(a, "e1", 11 * 60);
  });
  it("takes no drops for someone who left", () => {
    const onMove = vi.fn();
    const { container } = render(<CalendarGrid label="Day" hours={[9, 10, 11]} movable={() => true} onOpen={() => {}} onMove={onMove}
      columns={[{ id: "", title: "Unassigned", visits: [v("Ann", "10:00")] }, { id: "old", title: "Left", shut: true, visits: [] }]} />);
    const to = container.querySelector('[data-column="old"]')!;
    at("dragStart", screen.getByRole("button", { name: /Ann/ }), 0); at("dragOver", to, 128); at("drop", to, 128);
    expect(onMove).not.toHaveBeenCalled();
  });
  it("can't drag a visit that isn't movable, but opens it", () => {
    const onOpen = vi.fn();
    render(<CalendarGrid label="Day" hours={[9, 10]} movable={(x) => x.status === "booked"} onOpen={onOpen} onMove={() => {}} columns={[{ id: "", title: "Unassigned", visits: [v("Dan", "09:00", { status: "done" })] }]} />);
    const card = screen.getByRole("button", { name: /Dan/ });
    expect(card).toHaveAttribute("draggable", "false");
    fireEvent.click(card); expect(onOpen).toHaveBeenCalled();
  });
});
