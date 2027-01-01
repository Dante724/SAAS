// The board, the scheduler and receipt printing, split out of the Work orders page by PR 360.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import BoardView from "./BoardView";
import SchedulerView from "./SchedulerView";
import { receiptsHtml } from "./printReceipts";
import type { Order } from "./types";

const reply = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 409, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const today = (h: number) => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}T${String(h).padStart(2, "0")}:00:00`; };
const norm = (s?: string) => (s || "").toLowerCase().replace(/\s+/g, "_");
beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("board", () => {
  const statuses = [{ id: "s1", key: "new", name: "Just in", color: "#378ADD", wip_limit: 1 }, { id: "s2", key: "ready", name: "Ready" }];
  const rows: Order[] = [
    { id: "o1", order_number: "WO-1", status: "new", client: { name: "Ann" }, assigned_to: { id: "e1", name: "Tess" } },
    { id: "o2", order_number: "WO-2", status: "new", client: { name: "Bo" } },
  ];
  const board = (p: Partial<Parameters<typeof BoardView>[0]> = {}) => render(<BoardView statuses={statuses} rows={rows} countFor={(k) => (k === "new" ? 2 : 0)} norm={norm} tags={() => null} onOpen={vi.fn()} onStatusChange={vi.fn()} {...p} />);

  it("warns when a status holds more jobs than its limit", () => {
    board();
    expect(screen.getByText("2 of 1")).toBeTruthy();
    expect(screen.getAllByText("Over WIP limit")).toHaveLength(1);
  });
  it("changes a status from the card without opening the job", async () => {
    const onOpen = vi.fn(), onStatusChange = vi.fn(), u = userEvent.setup();
    board({ onOpen, onStatusChange });
    await u.click(screen.getByRole("button", { name: "Change status of WO-1, now Just in" }));
    await u.click(screen.getByRole("button", { name: "Ready" }));
    expect(onStatusChange).toHaveBeenCalledWith("o1", "ready");
    expect(onOpen).not.toHaveBeenCalled();
  });
  it("moves a job by dragging it, and does nothing on its own column", () => {
    const onStatusChange = vi.fn();
    board({ onStatusChange });
    const card = screen.getByText("Ann").closest('[draggable="true"]')!;
    fireEvent.dragStart(card); fireEvent.drop(screen.getByRole("region", { name: "Just in" }));
    expect(onStatusChange).not.toHaveBeenCalled();
    fireEvent.dragStart(card); fireEvent.dragOver(screen.getByRole("region", { name: "Ready" })); fireEvent.drop(screen.getByRole("region", { name: "Ready" }));
    expect(onStatusChange).toHaveBeenCalledWith("o1", "ready");
  });
  it("says where finished jobs are instead of calling their column empty", () => {
    board({ countFor: (k) => (k === "new" ? 2 : 3) });
    expect(screen.getByText("The table shows these 3 jobs.")).toBeTruthy();
    expect(screen.queryByText("Nothing here")).toBeNull();
  });
  it("only opens jobs for a role that can't change a status", async () => {
    const onOpen = vi.fn(), u = userEvent.setup();
    board({ canMove: false, onOpen });
    expect(document.querySelector('[draggable="true"]')).toBeNull();
    expect(screen.queryByRole("button", { name: /^Change status/ })).toBeNull();
    await u.click(screen.getByText("Ann"));
    expect(onOpen).toHaveBeenCalled();
  });
  it("groups by technician, with unassigned jobs last", async () => {
    const u = userEvent.setup();
    board();
    await u.click(screen.getByRole("button", { name: "Board settings" }));
    await u.click(screen.getByRole("radio", { name: "Technician" }));
    expect(screen.getByText("Grouped by technician")).toBeTruthy();
    expect(screen.queryByText("Over WIP limit")).toBeNull();
  });
});

describe("scheduler", () => {
  const jobs = [
    { id: "o1", order_number: "WO-1", status: "new", client_name: "Ann", scheduled_for: today(6), assigned_to_id: "e1", assigned_to_name: "Tess", priority: 2 },
    { id: "o2", order_number: "WO-2", status: "new", client_name: "Bo", scheduled_for: today(11), assigned_to_id: null, assigned_to_name: null, priority: 0 },
  ];
  const show = (p: Partial<Parameters<typeof SchedulerView>[0]> = {}) => render(<SchedulerView allOrders={[]} filters={{ q: "", assignee: "", priority: "" }} stOf={() => ({ id: "s", name: "Just in" })} onOpen={vi.fn()} onRefetch={vi.fn()} refreshKey={0} onCreate={vi.fn()} {...p} />);
  beforeEach(() => vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("/scheduler/range") ? reply({ items: jobs }) : reply({ items: [], technicians: [] }))));

  it("follows the page's search and filters", async () => {
    show({ filters: { q: "ann", assignee: "", priority: "" } });
    expect(await screen.findByText("WO-1")).toBeTruthy();
    expect(screen.queryByText("WO-2")).toBeNull();
    expect(screen.getByText("1 scheduled")).toBeTruthy();
  });
  it("keeps a job booked before opening time on the day grid", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("button", { name: "Day" }));
    expect(await screen.findByText("WO-1")).toBeTruthy();
    expect(screen.getByText("6:00 AM")).toBeTruthy();
  });
  it("offers no way to add a job to a role that can't create one", async () => {
    const { unmount } = show();
    expect((await screen.findAllByRole("button", { name: /Add a job/ })).length).toBeGreaterThan(0);
    unmount();
    show({ onCreate: undefined });
    await screen.findByText("WO-1");
    expect(screen.queryByRole("button", { name: /Add a job/ })).toBeNull();
  });
  it("narrows by the page's status too", async () => {
    show({ filters: { q: "", assignee: "", priority: "", status: "done" } });
    expect(await screen.findByText("0 scheduled")).toBeTruthy();
  });
  // Drag a job onto a technician's day and see what is sent.
  const dragOnto = async (p: Partial<Parameters<typeof SchedulerView>[0]>, job: RegExp, name: string) => {
    const u = userEvent.setup(), sent: any[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") { sent.push(JSON.parse(String(init.body))); return reply({ ok: true }); }
      return url.includes("/scheduler/range") ? reply({ items: jobs }) : url.includes("/staff/employees") ? reply({ items: [{ id: "e1", name: "Tess" }, { id: "e2", name: "Uma" }] }) : reply({ items: [], technicians: [] });
    }));
    show(p);
    await u.click(screen.getByRole("button", { name: "Technicians" }));
    const card = await screen.findByRole("button", { name: job });
    const row = (await screen.findByText(name)).closest(".grid") as HTMLElement;
    const cell = row.children[1 + ((new Date().getDay() + 6) % 7)];
    fireEvent.dragStart(card); fireEvent.dragOver(cell); fireEvent.drop(cell);
    return sent;
  };
  it("hands a job to the technician it is dropped on", async () => {
    const sent = await dragOnto({}, /Bo, WO-2/, "Uma");
    await waitFor(() => expect(sent).toEqual([{ assigned_to_id: "e2" }]));
  });
  it("takes a job off a technician when it is dropped on Unassigned", async () => {
    const sent = await dragOnto({}, /Ann, WO-1/, "Unassigned");
    await waitFor(() => expect(sent).toEqual([{ assigned_to_id: "" }]));
  });
  it("doesn't hand a job over without the assign right, nor move one without the edit right", async () => {
    expect(await dragOnto({ canAssign: false }, /Bo, WO-2/, "Uma")).toEqual([]);
    cleanup();
    show({ canMove: false });
    expect((await screen.findByRole("button", { name: /Bo, WO-2/ })).getAttribute("draggable")).toBe("false");
  });
  it("tells of a refused change even when a later one went through, and keeps what was saved", async () => {
    const u = userEvent.setup(), sent: any[] = []; let refuse = (_: Response) => {};
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") { sent.push(JSON.parse(String(init.body))); return sent.length === 1 ? new Promise<Response>((r) => { refuse = r; }) : reply({ ok: true }); }
      return url.includes("/scheduler/range") ? reply({ items: jobs }) : url.includes("/staff/employees") ? reply({ items: [{ id: "e1", name: "Tess" }, { id: "e2", name: "Uma" }] }) : reply({ items: [], technicians: [] });
    }));
    show();
    await u.click(screen.getByRole("button", { name: "Technicians" }));
    const day = (new Date().getDay() + 6) % 7, other = day ? 0 : 1;
    const put = (who: string, d: number) => { const cell = (screen.getByText(who).closest(".grid") as HTMLElement).children[1 + d]; fireEvent.dragStart(screen.getByRole("button", { name: /Ann, WO-1/ })); fireEvent.dragOver(cell); fireEvent.drop(cell); return cell; };
    await screen.findByRole("button", { name: /Ann, WO-1/ }); await screen.findByText("Uma");
    put("Uma", day); await waitFor(() => expect(sent).toHaveLength(1)); put("Uma", other);
    refuse({ ok: false, status: 422, headers: new Headers(), json: async () => ({ detail: "No" }), text: async () => "{\"detail\":\"No\"}" } as Response);
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(Object.keys(sent[1])).toEqual(["scheduled_for"]);
    const tess = (screen.getByText("Tess").closest(".grid") as HTMLElement).children[1 + other] as HTMLElement;
    await waitFor(() => expect(tess.textContent).toContain("Ann"));
    expect(await screen.findByText(/move the job/)).toBeTruthy();
  });
  it("goes one month on from the 31st", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date(2027, 0, 31, 12) });
    try {
      const u = userEvent.setup();
      show();
      await u.click(screen.getByRole("button", { name: "Month" }));
      await u.click(screen.getByRole("button", { name: "Next" }));
      expect(screen.getByText("February 2027")).toBeTruthy();
    } finally { vi.useRealTimers(); }
  });
  it("keeps a column for a chosen technician who has left", async () => {
    const u = userEvent.setup();
    show({ filters: { q: "", assignee: "gone", assigneeName: "Old Hand", priority: "" } });
    await u.click(await screen.findByRole("button", { name: "Day" }));
    expect(await screen.findByText("Old Hand")).toBeTruthy();
  });
  it("opens the job", async () => {
    const onOpen = vi.fn(), u = userEvent.setup();
    show({ onOpen });
    await u.click(await screen.findByText("WO-2"));
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "o2" })));
  });
});

it("prints customer text as text, never as page code", () => {
  const html = receiptsHtml([{ id: "o1", order_number: "WO-1", status: "new", total: 5, client: { name: "<img src=x onerror=alert(1)>" } }], () => "Just in");
  expect(html).not.toContain("<img");
  expect(html).toContain("&lt;img");
});
