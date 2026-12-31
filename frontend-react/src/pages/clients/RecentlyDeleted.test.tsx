// P2-14/15: a delete says what went and offers Undo (a restore), and Clients › Recently deleted lists
// what can still come back (name, when, who, days left) with a Restore button. Without the delete
// right the view stays reachable and says why it is empty (owner rule: grey, don't hide).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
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
// @zxing is an optional dep absent from this worktree's node_modules; stub the scanner so ClientsHub's
// transitive import of it doesn't break test collection.
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));

import ClientsHub, { balanceText, deleteOneBody, deleteOneTitle, deletedText } from "./ClientsHub";
import { daysLeftText } from "./RecentlyDeletedDrawer";

type Call = { method: string; url: string };
let calls: Call[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const DELETED = [{ client_id: "z", name: "Zoe Old", phone: "+1 555 0100", email: null, deleted_at: "2026-12-01T10:00:00", deleted_by: "Sam Owner", days_left: 20 }];

beforeEach(() => {
  calls = []; perms.deny = new Set(); dialogs.confirm.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url: String(url) });
    if (String(url).includes("/clients/recently-deleted") && method === "GET") return reply({ items: DELETED, keep_days: 30 });
    if (String(url).includes("/restore")) return reply({ ok: true });
    if (method === "DELETE") return reply({ ok: true, restorable: true });
    if (/\/clients(\?|$)/.test(String(url))) return reply({ items: [{ id: "a", name: "Ada" }], total: 1 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Contacts › delete with Undo", () => {
  it("the confirm says it can be restored, and the success message offers Undo", async () => {
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByRole("button", { name: /More actions for Ada/ }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /Delete/ }));
    expect(dialogs.confirm.mock.calls[0][0]).toBe(deleteOneBody("Ada"));
    expect(dialogs.confirm.mock.calls[0][1]).toMatchObject({ title: deleteOneTitle("Ada"), danger: true });
    const banner = await screen.findByTestId("deleted-banner");
    expect(banner.textContent).toContain("Deleted Ada.");
    await userEvent.click(within(banner).getByRole("button", { name: /Undo/ }));
    const restore = calls.find((c) => c.url.includes("/clients/recently-deleted/a/restore"));
    expect(restore?.method).toBe("POST");
    expect(screen.queryByTestId("deleted-banner")).toBeNull();
  });

  it("the row menu has no Delete for a role without the delete right", async () => {
    perms.deny = new Set(["can_delete_clients"]);
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByRole("button", { name: /More actions for Ada/ }));
    expect(await screen.findByRole("menuitem", { name: /Open/ })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /Delete/ })).toBeNull();
  });

  it("words the message for one or many", () => {
    expect(deletedText(["Ada"])).toBe("Deleted Ada.");
    expect(deletedText(["Ada", "Bea"])).toBe("Deleted 2 contacts.");
    expect(daysLeftText(1)).toBe("1 day left");
    expect(daysLeftText(30)).toBe("30 days left");
    expect(daysLeftText(0)).toBe("Goes today");
  });
});

describe("Contacts › Recently deleted", () => {
  it("lists name, date, who and days left, and restores", async () => {
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByRole("button", { name: /Recently deleted/ }));
    const row = await screen.findByTestId("deleted-row");
    expect(row.textContent).toContain("Zoe Old");
    expect(row.textContent).toContain("Sam Owner");
    expect(row.textContent).toContain("20 days left");
    await userEvent.click(within(row).getByRole("button", { name: /Restore/ }));
    expect(calls.some((c) => c.method === "POST" && c.url.includes("/clients/recently-deleted/z/restore"))).toBe(true);
    expect(screen.queryByTestId("deleted-row")).toBeNull();
    expect(await screen.findByText(/Restored Zoe Old/)).toBeTruthy();
  });

  it("without the delete right the Recently deleted button is not shown", async () => {
    perms.deny = new Set(["can_delete_clients"]);
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await screen.findByText("Ada");
    expect(screen.queryByRole("button", { name: /Recently deleted/ })).toBeNull();
    expect(calls.some((c) => c.url.includes("/clients/recently-deleted"))).toBe(false);
  });
});

describe("restoredText (review: links to rows deleted since are named)", () => {
  it("says plainly which links didn't come back", async () => {
    const { restoredText } = await import("./ClientsHub");
    expect(restoredText("Ann")).toBe("Restored Ann.");
    expect(restoredText("Ann", ["payer link not restored"])).toBe("Restored Ann. Payer link not restored (deleted since).");
  });
});

describe("Contacts › merge preview balance", () => {
  it("shows the currency and says plainly when nothing is owed", () => {
    expect(balanceText(0)).toBe("Nothing owed");
    expect(balanceText(null)).toBe("—");   // 392: a withheld supplier total is a dash, not a false "Nothing owed"
    expect(balanceText(1250)).toMatch(/1,250 owed$/);
    expect(balanceText(-40)).toMatch(/40 credit$/);
    expect(balanceText(-40)).not.toMatch(/−/);
  });
});
