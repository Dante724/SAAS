// The clock on each line of work, and the job's timer that asks which line. The browser's clock is
// faked, so nothing here depends on when the tests run.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("../../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import { againstBooked, clockText, minutesText, secondsOf, type OnLine } from "./clock";
import JobTimer, { TimeSoFar } from "./JobTimer";
import LineClock from "./LineClock";

const T0 = new Date("2026-12-30T23:59:50Z").getTime();       // ten seconds before midnight: a day change must not matter
beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(T0); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
const later = (sec: number) => act(() => { vi.advanceTimersByTime(sec * 1000); });

const person = (over: Partial<OnLine>): OnLine => ({ employee_id: "me", name: "Priya Patel", order_line_id: "l1", total_seconds: 1512, running: false, paused: false, entry_ids: [], jobs: 1, ...over });
const mineOn = (over: Partial<OnLine> = {}) => person({ running: true, entry_ids: ["e1"], ...over });
const rahul = (over: Partial<OnLine> = {}) => person({ employee_id: "r", name: "Rahul Verma", total_seconds: 843, running: true, entry_ids: ["e2"], ...over });
const acts = () => ({ onStart: vi.fn(async () => {}), onPause: vi.fn(async () => {}), onStop: vi.fn(async () => {}) });
const show = (people: OnLine[], props: any = {}) => {
  const a = acts();
  return { ...a, ...render(<LineClock name="Keyboard" people={people} at={T0} booked={1} me="me" canClock {...a} {...props} />) };
};
const buttons = () => screen.queryAllByRole("button").map((b) => b.textContent);

describe("the clock on a line", () => {
  it("not started: only Clock in", () => {
    const a = show([]);
    expect(buttons()).toEqual(["Clock in"]);
    expect(screen.queryByRole("progressbar")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Clock in to Keyboard" }));
    expect(a.onStart).toHaveBeenCalled();
  });

  it("working: counts on past midnight, with what is left and a bar", () => {
    const a = show([mineOn()]);
    expect(buttons()).toEqual(["Pause", "Clock out"]);
    expect(screen.getByText("25:12")).toHaveClass("text-emerald-700");
    expect(screen.getByText("34 min left")).toBeInTheDocument();
    later(60);
    expect(screen.getByText("26:12")).toBeInTheDocument();
    expect(screen.getByText("33 min left")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Time used on Keyboard" })).toHaveAttribute("aria-valuetext", "26 min of 1 h");
    fireEvent.click(screen.getByRole("button", { name: "Pause Keyboard" }));
    fireEvent.click(screen.getByRole("button", { name: "Clock out of Keyboard" }));
    expect(a.onPause).toHaveBeenCalledWith(["e1"]);
    expect(a.onStop).toHaveBeenCalledWith(["e1"]);
  });

  it("jobs running at once share each second", () => {
    show([mineOn({ jobs: 2 })]);
    later(60);
    expect(screen.getByText("25:42")).toBeInTheDocument();
  });

  it("two of a person's timers on one line: both count, and both are paused or stopped", () => {
    const a = show([mineOn({ entry_ids: ["e1", "e2"], jobs: 2 })]);
    later(60);
    expect(screen.getByText("26:12")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pause Keyboard" }));
    fireEvent.click(screen.getByRole("button", { name: "Clock out of Keyboard" }));
    expect(a.onPause).toHaveBeenCalledWith(["e1", "e2"]);
    expect(a.onStop).toHaveBeenCalledWith(["e1", "e2"]);
  });

  it("stops counting at the 12 h a timer is stopped at", () => {
    show([mineOn({ total_seconds: 12 * 3600 - 30, left_seconds: 30 })], { booked: 0 });
    later(120);
    expect(screen.getByText("12:00:00")).toBeInTheDocument();
  });

  it("paused: Resume, and the time stands still", () => {
    show([person({ paused: true })]);
    expect(buttons()).toEqual(["Resume"]);
    later(120);
    expect(screen.getByText("25 min")).toBeInTheDocument();
    expect(screen.getByText("34 min left")).toBeInTheDocument();
  });

  it("longer than booked: amber, and by how much", () => {
    show([mineOn({ total_seconds: 4360 })]);
    expect(screen.getByText("1:12:40")).toHaveClass("text-amber-800");
    expect(screen.getByText("12 min over")).toHaveClass("text-amber-800");
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  });

  it("someone else is on it: their name, and Clock in is still there", () => {
    show([rahul()], { booked: 0.5 });
    expect(buttons()).toEqual(["Clock in"]);
    expect(screen.getByText("14:03")).toBeInTheDocument();
    expect(screen.getByText("Rahul")).toBeInTheDocument();
    expect(screen.getByText("15 min left")).toBeInTheDocument();
  });

  it("two people on it: their time together", () => {
    show([mineOn(), rahul()]);
    expect(screen.getByText("39:15")).toBeInTheDocument();
    expect(screen.getByText("with Rahul")).toBeInTheDocument();
    later(30);
    expect(screen.getByText("40:15")).toBeInTheDocument();
  });

  it("nothing booked: time but no bar and nothing left", () => {
    show([mineOn()], { booked: 0 });
    expect(screen.getByText("25:12")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByText(/left|over/)).toBeNull();
  });

  it("finished: keeps what was worked against what was booked", () => {
    const { unmount } = show([person({})]);
    expect(screen.getByText("Worked 25 min of 1 h")).toBeInTheDocument();
    unmount();
    show([person({ total_seconds: 4360 })]);
    expect(screen.getByText("Worked 1 h 12 min of 1 h")).toBeInTheDocument();
    expect(screen.getByText("12 min over")).toBeInTheDocument();
  });

  it("someone who can't clock in reads who and how long, and nothing when there is no time", () => {
    const { unmount } = show([mineOn({ employee_id: "p" })], { canClock: false });
    expect(buttons()).toEqual([]);
    expect(screen.getByText("25:12")).toBeInTheDocument();
    expect(screen.getByText("Priya")).toBeInTheDocument();
    unmount();
    const none = show([], { canClock: false });
    expect(none.container).toBeEmptyDOMElement();
  });

  it("the keyboard stays on the clock when its buttons change", () => {
    const a = acts();
    const el = (people: OnLine[]) => <LineClock name="Keyboard" people={people} at={T0} booked={1} me="me" canClock {...a} />;
    const { rerender } = render(el([]));
    const b = screen.getByRole("button", { name: "Clock in to Keyboard" });
    b.focus(); fireEvent.click(b); b.blur();
    rerender(el([mineOn()]));
    expect(screen.getByRole("button", { name: "Pause Keyboard" })).toHaveFocus();
  });
});

describe("the job's timer", () => {
  const line = (id: string, description: string, booked_hours = 0) => ({ id, description, booked_hours, line_type: "labour" });
  const timer = (lines: any[], people: OnLine[] = []) => {
    const a = { onStart: vi.fn(async () => {}), onStop: vi.fn(async () => {}) };
    render(<JobTimer orderId="o1" people={people} at={T0} me="me" lines={lines} {...a} />);
    return a;
  };

  it("asks which work when there is more than one, with the whole job as a choice", () => {
    const a = timer([line("l1", "Keyboard", 1), line("l2", "Clean", 0.5)]);
    fireEvent.click(screen.getByRole("button", { name: "Timer" }));
    const menu = screen.getByRole("menu", { name: "What are you working on?" });
    expect(within(menu).getAllByRole("menuitem").map((b) => b.textContent)).toEqual(["Keyboard1 h booked", "Clean30 min booked", "The whole job"]);
    expect(a.onStart).not.toHaveBeenCalled();
    fireEvent.click(within(menu).getByRole("menuitem", { name: /Clean/ }));
    expect(a.onStart).toHaveBeenCalledWith(expect.objectContaining({ id: "l2" }));
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Timer" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "The whole job" }));
    expect(a.onStart).toHaveBeenLastCalledWith(undefined);
  });

  it("with one line or none it starts at once", () => {
    const one = timer([line("l1", "Keyboard")]);
    fireEvent.click(screen.getByRole("button", { name: "Timer" }));
    expect(one.onStart).toHaveBeenCalledWith(expect.objectContaining({ id: "l1" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("shows this person's own time across the job, and stops only their clocks", () => {
    const a = timer([line("l1", "Keyboard")], [mineOn(), person({ order_line_id: null, total_seconds: 60 }), rahul()]);
    const b = screen.getByRole("button", { name: "Stop your timer, 26 min" });
    expect(b).toHaveTextContent("26:12");
    later(5);
    expect(b).toHaveTextContent("26:17");
    fireEvent.click(b);
    expect(a.onStop).toHaveBeenCalledWith(["e1"]);
  });

  it("someone else working on the job leaves this person's Timer to start", () => {
    timer([line("l1", "Keyboard")], [rahul()]);
    expect(screen.getByRole("button", { name: "Timer" })).toBeInTheDocument();
  });

  it("time so far counts everyone", () => {
    render(<TimeSoFar total={2355} people={[mineOn(), rahul()]} at={T0} />);
    expect(screen.getByText("39 min")).toBeInTheDocument();
    later(30);
    expect(screen.getByText("40 min")).toBeInTheDocument();
  });
});

it("words and sums", () => {
  expect([0, 59, 60, 1512, 4360].map(clockText)).toEqual(["0:00", "0:59", "1:00", "25:12", "1:12:40"]);
  expect([0, 3899].map(minutesText)).toEqual(["0 min", "1 h 4 min"]);
  expect(againstBooked(3599, 1)).toEqual({ over: false, text: "Under 1 min left" });
  expect(againstBooked(3601, 1)).toEqual({ over: true, text: "Under 1 min over" });
  expect(againstBooked(1800, 2)).toEqual({ over: false, text: "1 h 30 min left" });
  expect(secondsOf([mineOn({ jobs: 3 })], 30)).toBe(1522);
});
