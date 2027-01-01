// Moving an inquiry on the pipeline: drag, the card's menu, Won asks what to make, a refusal puts
// the card back, and a role that can't change inquiries gets no way to move them.
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: vi.fn() }));
let perms: Record<string, boolean> = {};
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => { const me = { is_owner: false, permissions: perms }; return { me, loading: false, can: (c?: string) => real.canPerm(me, c), fmt: String, refresh: async () => {} }; } };
});
import InquiriesHub from "./InquiriesHub";
import { nextStages, type Lead } from "./inquiries";

const lead = (id: string, name: string, status: string, more: Partial<Lead> = {}): Lead => ({ id, name, status, source: "phone", created_at: `2026-12-0${id.length}T09:00:00`, ...more });
let refuse = false;
let calls: { m: string; url: string; body?: any }[] = [];
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const A = lead("a", "Ava", "new"), L = lead("l", "Lou", "lost"), W = lead("w", "Wes", "won", { converted_order_id: "o9", converted_order_number: "WO-9" });

beforeEach(() => {
  refuse = false; calls = []; perms = { can_view_leads: true, can_create_tickets: true, can_create_estimates: true };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const m = init?.method || "GET", body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ m, url, body });
    if (url.includes("/leads/board")) return reply({ columns: [{ key: "new", label: "New", cards: [A] }, { key: "in_progress", label: "In progress", cards: [] }, { key: "won", label: "Won", cards: [W] }, { key: "lost", label: "Lost", cards: [L] }] });
    if (m === "PATCH") return refuse ? reply({ detail: "This inquiry is already a job" }, 409) : reply({ ...A, ...body });
    if (url.includes("/convert")) return reply({ order_id: "o1", order_number: "WO-1" });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const show = async () => { render(<MemoryRouter><InquiriesHub /></MemoryRouter>); await screen.findByText("Ava"); };
const col = (name: string) => screen.getByRole("region", { name });
const cardOf = (name: string) => screen.getByText(name).closest('[role="button"]') as HTMLElement;
function drag(name: string, to: string) { fireEvent.dragStart(cardOf(name)); fireEvent.dragOver(col(to)); fireEvent.drop(col(to)); }
const patches = () => calls.filter((c) => c.m === "PATCH");

describe("moving an inquiry", () => {
  it("drags to another stage and saves it", async () => {
    await show();
    drag("Ava", "In progress");
    expect(within(col("In progress")).getByText("Ava")).toBeInTheDocument();
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).toMatchObject({ url: expect.stringContaining("/leads/a"), body: { status: "in_progress" } });
    expect(await screen.findByText("Moved to In progress")).toBeInTheDocument();
  });
  it("puts the card back and says why when the server refuses", async () => {
    refuse = true; await show();
    drag("Ava", "Lost");
    expect(await screen.findByText(/already a job/)).toBeInTheDocument();
    expect(within(col("New")).getByText("Ava")).toBeInTheDocument();
  });
  it("saves nothing when dropped on its own stage", async () => {
    await show(); drag("Ava", "New");
    expect(patches()).toHaveLength(0);
  });
  it("asks what to make when dropped on Won, and only then makes it", async () => {
    await show(); drag("Ava", "Won");
    const box = await screen.findByRole("dialog");
    expect(calls.some((c) => c.url.includes("/convert"))).toBe(false);
    await userEvent.click(within(box).getByRole("button", { name: "Create estimate" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/leads/a/convert?is_estimate=true"))).toBe(true));
    expect(patches()).toHaveLength(0);
  });
  it("moves from the card's menu, without opening the card", async () => {
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Move Ava to another stage" }));
    await userEvent.click(await screen.findByRole("button", { name: "Lost" }));
    await waitFor(() => expect(patches()[0].body).toEqual({ status: "lost" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("keeps an inquiry with a work order where it is, and a lost one out of Won", async () => {
    await show();
    expect(cardOf("Wes")).toHaveAttribute("draggable", "false");
    drag("Lou", "Won");
    expect(await screen.findByText(/Reopen it first/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("gives a view-only role nothing to move, add or set up", async () => {
    perms = { can_view_leads: true, can_create_tickets: false, can_create_estimates: false, can_manage_settings: false }; await show();
    expect(cardOf("Ava")).toHaveAttribute("draggable", "false");
    for (const name of [/Move Ava/, "New inquiry", "Types"]) expect(screen.queryByRole("button", { name })).toBeNull();
    await userEvent.click(screen.getByText("Ava"));
    const panel = await screen.findByRole("dialog");
    expect(within(panel).getByLabelText(/^Name/)).toBeDisabled();
    for (const name of ["Create work order", "Mark lost", "Start"]) expect(within(panel).queryByRole("button", { name })).toBeNull();
  });
  it("offers only what each right allows", () => {
    expect(nextStages(A, { edit: false, estimate: true })).toEqual(["won"]);
    expect(nextStages(A, { edit: true, estimate: false })).toEqual(["in_progress", "won", "lost"]);
    expect(nextStages(L, { edit: true, estimate: true })).toEqual(["new", "in_progress"]);
    expect(nextStages(W, { edit: true, estimate: true })).toEqual([]);
  });
});
