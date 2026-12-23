// PR C2: gift cards on the customer screen. Staff see codes masked ("GC-…1A2B"); a new card's full
// code is shown once, with Copy and "I've noted it"; the owner can export the full codes (hidden
// for everyone else, 22 Dec 2026); roles that can't look cards up or issue them don't see the section.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, fireEvent, waitFor, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const who = vi.hoisted(() => ({ me: null as any, denied: [] as string[] }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: who.me, can: (c?: string) => !c || !who.denied.includes(c) }) }));
const dl = vi.hoisted(() => ({ paths: [] as string[] }));
vi.mock("../../api/client", async (orig) => ({ ...(await orig<typeof import("../../api/client")>()), downloadAuthed: async (p: string) => { dl.paths.push(p); } }));

import GiftCardsSection from "./GiftCardsSection";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
type Call = { method: string; path: string; body: any };
let calls: Call[] = [];
let cards: any[] = [];
const FULL = "GC-7K2M-9QXD-4HTR-1A2B";

beforeEach(() => {
  calls = []; dl.paths = []; who.me = { id: "e1", is_owner: false, permissions: {} }; who.denied = [];
  cards = [{ id: "g1", code: "GC-…9F3C", code_last4: "9F3C", balance: 30, initial_value: 50, client_id: "c1", active: true, expires_at: null },
    { id: "g2", code: "GC-…0000", code_last4: "0000", balance: 10, initial_value: 10, client_id: "other", active: true, expires_at: null }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method, path: u.pathname, body });
    if (u.pathname === "/api/giftcards" && method === "GET") return reply({ items: cards });
    if (u.pathname === "/api/giftcards" && method === "POST") {
      cards = [{ id: "g3", code: "GC-…1A2B", code_last4: "1A2B", balance: body.value, initial_value: body.value, client_id: "c1", active: true, expires_at: null }, ...cards];
      return reply({ ...cards[0], code: FULL, code_full: FULL, shown_once: true, promotional: true }, 201);
    }
    return reply({});
  }));
});
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

const section = () => screen.getByRole("region", { name: "Gift cards" });

describe("GiftCardsSection", () => {
  it("lists this customer's cards with the code masked", async () => {
    render(<GiftCardsSection clientId="c1" canIssue />);
    expect(await within(section()).findByText("GC-…9F3C")).toBeInTheDocument();
    expect(within(section()).queryByText("GC-…0000")).toBeNull();    // another customer's card
  });

  it("shows a new card's full code once, with Copy and I've noted it, then only the masked code", async () => {
    const u = userEvent.setup();   // before the stub: user-event installs its own clipboard
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<GiftCardsSection clientId="c1" canIssue />);
    await within(section()).findByText("GC-…9F3C");
    await u.click(within(section()).getByRole("button", { name: /Issue gift card/ }));
    await u.type(within(section()).getByLabelText("Value"), "25");
    await u.selectOptions(within(section()).getByLabelText("Paid by"), "");   // nothing is chosen for the user
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    const panel = await within(section()).findByRole("region", { name: "New gift card code" });
    expect(within(panel).getByText(FULL)).toBeInTheDocument();
    expect(within(panel).getByText(/Shown once/)).toBeInTheDocument();
    expect(within(panel).getAllByRole("button").map((b) => b.textContent)).toEqual(["I've noted it", "Copy"]);
    await u.click(within(panel).getByRole("button", { name: "Copy" }));
    expect(writeText).toHaveBeenCalledWith(FULL);
    expect(await within(panel).findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(await within(section()).findByText("GC-…1A2B")).toBeInTheDocument();   // the list reloads, masked
    await u.click(within(panel).getByRole("button", { name: "I've noted it" }));
    expect(within(section()).queryByRole("region", { name: "New gift card code" })).toBeNull();
    expect(screen.queryByText(FULL)).toBeNull();
  });

  it("the owner can export the codes, after a confirm", async () => {
    who.me = { id: "o1", is_owner: true };
    render(<GiftCardsSection clientId="c1" canIssue />);
    const btn = await within(section()).findByRole("button", { name: /Export codes/ });
    expect(btn).toBeEnabled();
    await act(async () => { fireEvent.click(btn); });
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "Download" })); });
    await waitFor(() => expect(dl.paths).toEqual(["/giftcards/export.csv"]));
  });

  it("a role given the export right can export too", async () => {
    who.me = { id: "e2", is_owner: false, permissions: { can_export_gift_card_codes: true } };
    render(<GiftCardsSection clientId="c1" canIssue={false} />);
    expect(await within(section()).findByRole("button", { name: /Export codes/ })).toBeEnabled();
  });

  it("for a manager without the export right, Export codes is hidden, with no hint", async () => {
    render(<GiftCardsSection clientId="c1" canIssue />);
    await within(section()).findByText("GC-…9F3C");
    expect(within(section()).queryByRole("button", { name: /Export codes/ })).toBeNull();
    expect(within(section()).queryByText(/Only the owner can export/)).toBeNull();
  });

  it("a role that can't look cards up or issue them doesn't see the section and nothing is fetched", async () => {
    who.denied = ["can_take_payments", "can_view_finance"];
    render(<GiftCardsSection clientId="c1" canIssue={false} />);
    expect(screen.queryByRole("region", { name: "Gift cards" })).toBeNull();
    expect(screen.queryByText(/Ask someone/)).toBeNull();
    expect(calls.some((c) => c.path === "/api/giftcards")).toBe(false);
  });

  it("an error from the server is shown as its sentence", async () => {
    vi.mocked(fetch).mockImplementation(async (url: any, init?: RequestInit) => {
      const p = new URL(url, "http://x").pathname;
      if (p === "/api/giftcards" && init?.method === "POST") return reply({ detail: "Gift card value must be more than 0 and at most 10,000" }, 422);
      return reply({ items: [] });
    });
    const u = userEvent.setup();
    render(<GiftCardsSection clientId="c1" canIssue />);
    await u.click(await within(section()).findByRole("button", { name: /Issue gift card/ }));
    await u.type(within(section()).getByLabelText("Value"), "99999");
    await u.selectOptions(within(section()).getByLabelText("Paid by"), "");
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    expect(await within(section()).findByRole("alert")).toHaveTextContent("Gift card value must be more than 0 and at most 10,000");
  });

  it("someone who can't issue cards doesn't see the Issue button (22 Dec 2026)", () => {
    render(<GiftCardsSection clientId="c1" canIssue={false} />);
    expect(screen.queryByRole("button", { name: "Issue gift card" })).toBeNull();
  });

  it("someone who can issue cards sees the Issue button enabled", async () => {
    render(<GiftCardsSection clientId="c1" canIssue />);
    expect(screen.getByRole("button", { name: "Issue gift card" })).toBeEnabled();
    await within(section()).findByText("GC-…9F3C");
  });
});
