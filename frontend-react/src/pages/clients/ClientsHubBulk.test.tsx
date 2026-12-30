// F18: the Contacts list deletes and exports the selection through the server. One request each
// (the old browser loop sent a DELETE per contact and stopped at the first error, and the export
// was built in the browser, skipping the export right and the owner alert). Without the right the
// button is greyed with the reason (owner rule: grey, don't hide).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  M: () => null,
}));
const dialogs = vi.hoisted(() => ({ confirm: vi.fn(async () => true), alert: vi.fn(async () => {}) }));
vi.mock("../../lib/dialog", async (orig) => ({ ...(await orig<any>()), confirmDialog: dialogs.confirm, alertDialog: dialogs.alert }));

import ClientsHub, { bulkDeleteTitle, bulkDeleteReport, BULK_DELETE_BODY } from "./ClientsHub";

type Call = { method: string; url: string; body?: any };
let calls: Call[] = [];
let bulkReply: any = { deleted: [], skipped: [] };
const reply = (body: unknown, type = "application/json") => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": type }), json: async () => body, text: async () => JSON.stringify(body), blob: async () => new Blob(["x"]) }) as Response;
const ROWS = [{ id: "a", name: "Ada" }, { id: "b", name: "Bea" }, { id: "c", name: "Cy" }];

beforeEach(() => {
  calls = []; perms.deny = new Set(); dialogs.confirm.mockClear(); dialogs.alert.mockClear();
  bulkReply = { deleted: ["a", "c"], skipped: [{ id: "b", name: "Bea", reason: "history", message: "This contact has history … Merge it into another contact instead." }] };
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (String(url).includes("/clients/bulk-delete")) return reply(bulkReply);
    if (String(url).includes("/clients/export/csv")) return reply("name\n", "text/csv");
    if (/\/clients(\?|$)/.test(String(url))) return reply({ items: ROWS, total: ROWS.length });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function selectAll() {
  render(<MemoryRouter><ClientsHub /></MemoryRouter>);
  await screen.findByText("Ada");
  await userEvent.click(screen.getAllByRole("checkbox")[0]);   // select all
  return screen.getByText("3 selected").parentElement!;
}

describe("Contacts › bulk actions", () => {
  it("right-click on a selected row offers the same actions, without what the role can't do", async () => {
    perms.deny = new Set(["can_delete_clients"]);
    await selectAll();
    fireEvent.contextMenu(screen.getAllByText("Ada").at(-1)!.closest("tr")!);
    const menu = await screen.findByRole("menu");
    expect(within(menu).getAllByRole("button").map((b) => b.textContent)).toEqual(["Print", "Export", "Clear selection"]);
    await userEvent.click(within(menu).getByRole("button", { name: "Clear selection" }));
    expect(screen.queryByText("3 selected")).toBeNull();
  });
  it("bulk delete is a single request", async () => {
    const bar = await selectAll();
    await userEvent.click(within(bar).getByRole("button", { name: /Delete/ }));
    const writes = calls.filter((c) => c.method !== "GET");
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatchObject({ method: "POST", body: { ids: ["a", "b", "c"] } });
    expect(writes[0].url).toContain("/clients/bulk-delete");
  });

  it("shows what was deleted and what was kept with history", async () => {
    const bar = await selectAll();
    await userEvent.click(within(bar).getByRole("button", { name: /Delete/ }));
    expect(dialogs.alert).toHaveBeenCalledTimes(1);
    const [text, title] = dialogs.alert.mock.calls[0] as unknown as [string, string];
    expect(title).toMatch(/kept/i);
    expect(text).toContain("2 contacts deleted.");
    expect(text).toContain("Bea");
    expect(text.toLowerCase()).toContain("merge");
  });

  it("export selected posts the ids to the server", async () => {
    const bar = await selectAll();
    await userEvent.click(within(bar).getByRole("button", { name: /Export/ }));
    const post = calls.find((c) => c.url.includes("/clients/export/csv"));
    expect(post).toMatchObject({ method: "POST", body: { ids: ["a", "b", "c"] } });
  });

  it("export, merge and delete are hidden without the rights", async () => {
    perms.deny = new Set(["can_export_clients", "can_delete_clients"]);
    const bar = await selectAll();
    expect(within(bar).queryByRole("button", { name: /Export/ })).toBeNull();
    expect(within(bar).queryByRole("button", { name: /Merge/ })).toBeNull();
    expect(within(bar).queryByRole("button", { name: /Delete/ })).toBeNull();
    expect(within(bar).getByRole("button", { name: /Print/ })).toBeEnabled();
    expect(screen.queryByText(/permission/i)).toBeNull();
  });

  it("export, merge and delete show and work for a role with both rights", async () => {
    const bar = await selectAll();
    const exp = within(bar).getByRole("button", { name: /Export/ });
    expect(exp).toBeEnabled();
    expect(exp).toHaveTextContent(/^Export$/);   // same word as the stock bar, not "Export CSV"
    expect(within(bar).getByRole("button", { name: /Merge/ })).toBeEnabled();
    expect(within(bar).getByRole("button", { name: /Delete/ })).toBeEnabled();
  });
});

// Polish: real counts with the right singular or plural, never "contact(s)" or "merge them" for one.
describe("Contacts › bulk delete wording", () => {
  it("the confirm box names the real count in its title", async () => {
    const bar = await selectAll();
    await userEvent.click(within(bar).getByRole("button", { name: /Delete/ }));
    const [body, opts] = dialogs.confirm.mock.calls[0] as unknown as [string, { title: string }];
    expect(opts.title).toBe("Delete 3 contacts?");
    expect(body).toBe(BULK_DELETE_BODY);
    // P2-14: a delete is no longer final, and the box says how to get it back
    expect(body).toMatch(/^You can restore them from Recently deleted for 30 days\./);
    expect(body).not.toMatch(/can.t be undone/i);
    expect(bulkDeleteTitle(1)).toBe("Delete 1 contact?");
  });

  it("the report is plain sentences with the right singular or plural", () => {
    const one = bulkDeleteReport({ deleted: ["a", "c"], skipped: [{ id: "b", name: "Bea", reason: "history" }] });
    expect(one).toBe("2 contacts deleted. Bea was kept because they have jobs, invoices or devices. To remove them, merge them into another contact.");
    const two = bulkDeleteReport({ deleted: ["a"], skipped: [{ id: "b", name: "Bea", reason: "history" }, { id: "c", name: "Cy", reason: "history" }] });
    expect(two).toMatch(/^1 contact deleted\. Bea and Cy were kept because/);
    const three = bulkDeleteReport({ deleted: ["a"], skipped: [{ id: "b", name: "Bea", reason: "history" }, { id: "c", name: "Cy", reason: "history" }, { id: "d", name: null, reason: "history" }] });
    expect(three).toContain("Bea, Cy and 1 other contact were kept");
    const gone = bulkDeleteReport({ deleted: [], skipped: [{ id: "x", reason: "not_found" }] });
    expect(gone).toBe("No contacts were deleted. 1 couldn't be deleted (already gone or not yours).");
    for (const t of [one, two, three, gone]) expect(t).not.toContain("·");
  });
});
