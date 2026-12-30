// The Checklists tab: a part-or-service answer, clearing an answer, the older simple list, the
// closed-job lock, the fill-in right on its own, and the tab's amber dot after a change.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: [] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_work", name: "In work", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", sort_order: 2, is_terminal: true },
  { id: "s3", key: "frozen", name: "Frozen", status_group: "in_progress", sort_order: 3, locks_edits: true },
];
let status: string; let items: any[]; let simple: any[]; let sent: { url: string; body: any }[];
const listChanged = vi.fn();

beforeEach(() => {
  status = "in_work"; sent = []; listChanged.mockClear();
  items = [
    { id: "i1", label: "Screen", field_kind: "check_result", value: "pass", done: true },
    { id: "i2", label: "Part used", field_kind: "catalog_pick", required: true, value: null, done: false },
  ];
  simple = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PATCH") {
      const body = JSON.parse(String(init.body)); sent.push({ url, body });
      const id = url.split("/").pop();
      if ("done" in body) simple = simple.map((x) => (x.id === id ? { ...x, done: body.done } : x));
      else items = items.map((x) => (x.id === id ? { ...x, value: body.value?.ref_id ? { ...body.value, name: "Glass back" } : body.value, done: body.value != null } : x));
      return reply({});
    }
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/catalog/search")) return reply({ items: [
      { kind: "product", ref_id: "p1", name: "Glass back", price: 40 }, { kind: "bundle", ref_id: "b1", name: "Back kit", price: 90 }] });
    if (url.endsWith("/orders/o1")) return reply({ id: "o1", order_number: "WO-1", status, lines: [], total: 0,
      checklists_pending: [...items, ...simple].some((x) => x.required && !x.done) });
    if (url.match(/\/checklists\/cl1$/)) return reply({ id: "cl1", title: "Intake check", items });
    if (url.endsWith("/checklists")) return reply({ items: [{ id: "cl1", title: "Intake check" }] });
    if (url.endsWith("/orders/o1/checklist")) return reply({ items: simple });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied.codes = new Set(); });

async function openTab() {
  render(<MemoryRouter><WODrawer order={{ id: "o1", order_number: "WO-1", status, lines: [] } as any} onClose={() => {}} onChanged={listChanged} /></MemoryRouter>);
  await userEvent.click(await screen.findByRole("tab", { name: /Checklists/ }));
  await screen.findByText("Intake check");
}
const dot = () => screen.queryByRole("img", { name: "Checklist incomplete" });

describe("Checklists tab", () => {
  it("answers a part or service from the catalogue, and the dot goes at once", async () => {
    await openTab();
    await waitFor(() => expect(dot()).toBeInTheDocument());
    await userEvent.type(screen.getByRole("combobox", { name: "Part used" }), "back");
    await userEvent.click(await screen.findByRole("option", { name: /Glass back/ }));
    expect(sent[0].body).toEqual({ value: { kind: "product", ref_id: "p1" } });
    expect(await screen.findByText("Glass back")).toBeInTheDocument();
    await waitFor(() => expect(dot()).not.toBeInTheDocument());
    expect(listChanged).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Clear Part used" }));
    expect(sent[1].body).toEqual({ value: null });
    await waitFor(() => expect(dot()).toBeInTheDocument());
  });

  it("never lists kits in the part picker", async () => {
    await openTab();
    await userEvent.type(screen.getByRole("combobox", { name: "Part used" }), "back");
    await screen.findByRole("option", { name: /Glass back/ });
    expect(screen.queryByRole("option", { name: /Back kit/ })).not.toBeInTheDocument();
  });

  it("clears a result when the chosen answer is pressed again", async () => {
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Pass" }));
    expect(sent[0].body).toEqual({ value: null });
    await waitFor(() => expect(screen.getByRole("button", { name: "Pass" })).toHaveAttribute("aria-pressed", "false"));
  });

  it("shows the older simple list and ticks it", async () => {
    simple = [{ id: "f1", label: "Charger returned", required: true, done: false }];
    await openTab();
    await userEvent.click(await screen.findByRole("checkbox", { name: /Charger returned/ }));
    expect(sent[0]).toMatchObject({ body: { done: true } });
    expect(sent[0].url).toContain("/orders/o1/checklist/f1");
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Charger returned/ })).toBeChecked());
  });

  it("works for a role that has only the fill-in right", async () => {
    denied.codes = new Set(["can_edit_tickets", "can_create_checklist", "can_delete_checklist"]);
    await openTab();
    expect(await screen.findByRole("button", { name: "Fail" })).toBeInTheDocument();
    expect(screen.queryByText("Apply a checklist")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  });

  const noControls = () => {
    expect(screen.queryByRole("button", { name: "Pass" })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Part used" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Charger returned/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Attach")).not.toBeInTheDocument();
  };

  it("hides the controls without the fill-in right and keeps the answers", async () => {
    denied.codes = new Set(["can_edit_checklist"]);
    simple = [{ id: "f1", label: "Charger returned", required: true, done: true }];
    await openTab();
    expect(await screen.findByText("Pass")).toBeInTheDocument();
    expect(await screen.findByText("Charger returned")).toBeInTheDocument();
    noControls();
  });

  it.each([["done", /This job is closed/, ["can_edit_closed_ticket"]], ["frozen", /This status locks the job/, []]])(
    "is read only on a %s job and says why", async (key, why, codes) => {
      status = key; denied.codes = new Set(codes);
      await openTab();
      expect(await screen.findByText(why)).toBeInTheDocument();
      expect(screen.queryByText("Apply a checklist")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
      noControls();
    });
});
