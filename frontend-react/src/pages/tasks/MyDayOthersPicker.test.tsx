// QA H7: quick add's "Others" person picker ignored a mouse click. The person list (TeklySelect)
// draws its panel on <body>, outside the chip panel, so the chip panel's "click outside closes me"
// fired on mousedown and unmounted the list before the option's click landed. Unit tests normally
// get TeklySelect's native <select>; here it draws its real panel, as in the browser.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/JobPicker", () => ({ default: () => null }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: () => true }), hasFeature: () => false }));
vi.mock("../../components/TeklySelect", async (orig) => {
  const Real = ((await orig()) as any).default;
  return { default: (p: any) => <Real forcePanel {...p} /> };
});

import TasksHub from "./TasksHub";
import { resetShopTz } from "../../lib/shopTime";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const DAY = { date: "2026-11-11", catch_up: [], today: [{ id: "t1", title: "Open the till", due_at: null, assigned_to_id: "me", assignee_ids: ["me"] }],
  upcoming: [], later: [], done_today: [], counts: { catch_up: 0, today: 1, upcoming: 0, later: 0, done_today: 0 } };
let staff: { id: string; name: string }[] = [];
let posts: any[] = [];

beforeEach(() => {
  posts = []; resetShopTz();
  staff = [{ id: "me", name: "Me" }, { id: "e2", name: "Jane Kim" }, { id: "e3", name: "Tom Reed" }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = (init?.method || "GET").toUpperCase();
    if (method === "GET" && url.startsWith("/api/tasks/my-day")) return reply(DAY);
    if (method === "GET" && url.startsWith("/api/staff/employees")) return reply({ items: staff });
    if (method === "POST" && url === "/api/tasks") { const b = JSON.parse(String(init!.body)); posts.push(b); return reply({ id: "n1", title: b.title }); }
    if (method === "GET" && url.startsWith("/api/tasks?")) return reply({ items: [] });
    return reply({ ok: true });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

async function openPicker() {
  const u = userEvent.setup();
  render(<MemoryRouter initialEntries={["/tasks"]}><TasksHub /></MemoryRouter>);
  await screen.findByText("Open the till");
  const who = screen.getByRole("group", { name: "Who" });
  await u.click(within(who).getByRole("button", { name: "Others" }));
  const panel = screen.getByRole("dialog", { name: "Choose a person" });
  await u.click(within(panel).getByRole("combobox", { name: "Who it's for" }));
  return { u, who };
}

describe("Quick add › Others, picked with the mouse", () => {
  it("a click on a person picks them and the task is created for them", async () => {
    const { u, who } = await openPicker();
    await u.click(screen.getByRole("option", { name: "Tom Reed" }));
    expect(screen.queryByRole("dialog", { name: "Choose a person" })).not.toBeInTheDocument();
    expect(within(who).getByRole("button", { name: "Tom" })).toHaveAttribute("aria-pressed", "true");
    await u.type(screen.getByLabelText("Add a task"), "Order a new screen{Enter}");
    expect(posts[0]).toMatchObject({ title: "Order a new screen", assigned_to_id: "e3", assignee_ids: ["e3"] });
  });

  it("a long list: clicking its search box and then a person works too", async () => {
    staff = [{ id: "me", name: "Me" }, ...Array.from({ length: 14 }, (_, i) => ({ id: `s${i}`, name: `Staff ${String.fromCharCode(65 + i)}` }))];
    const { u, who } = await openPicker();
    await u.click(screen.getByRole("textbox", { name: "Search the list" }));
    await u.keyboard("Staff K");
    await u.click(screen.getByRole("option", { name: "Staff K" }));
    expect(within(who).getByRole("button", { name: "Staff" })).toHaveAttribute("aria-pressed", "true");
    await u.type(screen.getByLabelText("Add a task"), "Count the till{Enter}");
    expect(posts[0]).toMatchObject({ assigned_to_id: "s10" });
  });

  it("a click elsewhere on the page still closes the panel", async () => {
    const { u } = await openPicker();
    await u.click(screen.getByText("Open the till"));
    expect(screen.queryByRole("dialog", { name: "Choose a person" })).not.toBeInTheDocument();
  });
});
