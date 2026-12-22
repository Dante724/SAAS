// QA 12-13 bug 14: a gift card could only be issued free (as a promotion): the form never sent the
// account the customer's money went into. "Paid by" picks the cashbox; "Free" stays as a choice.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const STD = [{ id: "a-cash", name: "Front till", payment_option: "cash" }, { id: "a-card", name: "Card reader", payment_option: "card" }];
const who = vi.hoisted(() => ({ denied: [] as string[], accounts: "ok" as "ok" | "fail" | "hang", items: [] as any[], postHang: false }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", permissions: {}, currency_code: "USD" }, can: (c?: string) => !c || !who.denied.includes(c) }) }));

import GiftCardsSection from "./GiftCardsSection";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let posts: { body: any; key: string | null }[] = [];
beforeEach(() => {
  posts = []; who.denied = []; who.accounts = "ok"; who.items = STD; who.postHang = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"); const method = init?.method || "GET";
    if (u.pathname === "/api/cash/accounts" && who.accounts === "hang") return new Promise<Response>(() => {});
    if (u.pathname === "/api/cash/accounts" && who.accounts === "fail") return reply({ detail: "Server error" }, 500);
    if (u.pathname === "/api/cash/accounts") return reply({ items: who.items });
    if (u.pathname === "/api/giftcards" && method === "GET") return reply({ items: [] });
    if (u.pathname === "/api/giftcards" && method === "POST") {
      posts.push({ body: JSON.parse(String(init!.body)), key: new Headers(init?.headers as any).get("Idempotency-Key") });
      if (who.postHang) return new Promise<Response>(() => {});
      return reply({ id: "g9", code: "GC-AAAA-BBBB", code_full: "GC-AAAA-BBBB", code_last4: "BBBB", balance: 25, client_id: "c1", active: true }, 201);
    }
    return reply({});
  }));
});
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

const section = () => screen.getByRole("region", { name: "Gift cards" });
async function fill(u: ReturnType<typeof userEvent.setup>) {
  render(<GiftCardsSection clientId="c1" canIssue />);
  await u.click(await within(section()).findByRole("button", { name: /Issue gift card/ }));
  await u.type(within(section()).getByLabelText("Value"), "25");
}

describe("Selling a gift card", () => {
  it("takes the money into the picked account", async () => {
    const u = userEvent.setup();
    await fill(u);
    const paid = within(section()).getByLabelText("Paid by") as HTMLSelectElement;
    await vi.waitFor(() => expect(paid.value).toBe("a-cash"));
    await u.selectOptions(paid, "a-card");
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual(expect.objectContaining({ value: 25, client_id: "c1", account_id: "a-card" }));
    expect(posts[0].key).toBeTruthy();
  });

  it("can still issue a free promotional card, which sends no account", async () => {
    const u = userEvent.setup();
    await fill(u);
    await u.selectOptions(within(section()).getByLabelText("Paid by"), "");
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.account_id).toBeNull();
  });

  it("without the settings right, Free is not offered", async () => {
    who.denied = ["can_manage_settings"];
    const u = userEvent.setup();
    await fill(u);
    expect(within(section()).queryByRole("option", { name: /free/i })).toBeNull();
    expect(within(section()).queryByText(/needs/i)).toBeNull();
  });

  it("with the settings right, Free is offered and can be picked", async () => {
    const u = userEvent.setup();
    await fill(u);
    const free = within(section()).getByRole("option", { name: /free/i }) as HTMLOptionElement;
    expect(free.disabled).toBe(false);
  });

  it("never falls back to a free card while the accounts are still loading", async () => {
    who.accounts = "hang";
    const u = userEvent.setup();
    await fill(u);
    await u.click(within(section()).getByRole("button", { name: /Issue gift card|Loading/ }));
    await u.keyboard("{Enter}");
    expect(posts).toHaveLength(0);
  });

  it("if the accounts can't load, says so instead of issuing a free card", async () => {
    who.accounts = "fail";
    const u = userEvent.setup();
    await fill(u);
    await vi.waitFor(() => expect(within(section()).getByText(/Couldn't load the cash accounts/)).toBeTruthy());
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    expect(posts).toHaveLength(0);
  });

  // PR 317 review: never default to whichever account happens to be first.
  it("never preselects the first account when it isn't the one cash account", async () => {
    who.items = [{ id: "a-bank", name: "Bank", payment_option: "cashless" }, { id: "a-eur", name: "Euro till", payment_option: "cash", currency_code: "EUR" },
      { id: "a-till", name: "Front till", payment_option: "cash" }];
    const u = userEvent.setup();
    await fill(u);
    const paid = within(section()).getByLabelText("Paid by") as HTMLSelectElement;
    await vi.waitFor(() => expect(paid.value).toBe("a-till"));       // the base-currency cash till
  });

  it("with no obvious cash account, makes the user pick: Issue is greyed with the reason", async () => {
    who.items = [{ id: "a-bank", name: "Bank", payment_option: "cashless" }, { id: "t1", name: "Till 1", payment_option: "cash" }, { id: "t2", name: "Till 2", payment_option: "cash" }];
    const u = userEvent.setup();
    await fill(u);
    const btn = await within(section()).findByRole("button", { name: "Issue gift card" });
    await vi.waitFor(() => expect(btn).toBeDisabled());
    expect(btn).toHaveAttribute("title", "Pick which account was paid");
    await u.keyboard("{Enter}");                                     // Enter in the Value box doesn't get around it
    expect(posts).toHaveLength(0);
    await u.selectOptions(within(section()).getByLabelText("Paid by"), "t2");
    expect(btn).toBeEnabled();
    await u.click(btn);
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.account_id).toBe("t2");
  });

  it("if the accounts can't load, a free card still works for someone allowed to give one", async () => {
    who.accounts = "fail";
    const u = userEvent.setup();
    await fill(u);
    await vi.waitFor(() => expect(within(section()).getByText(/You can still issue a free card/)).toBeTruthy());
    await u.selectOptions(within(section()).getByLabelText("Paid by"), "");
    await u.click(within(section()).getByRole("button", { name: "Issue gift card" }));
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.account_id).toBeNull();
  });

  it("a second Enter while the first sale is still sending sells one card", async () => {
    who.postHang = true;
    const u = userEvent.setup();
    await fill(u);
    const paid = within(section()).getByLabelText("Paid by") as HTMLSelectElement;
    await vi.waitFor(() => expect(paid.value).toBe("a-cash"));
    const value = within(section()).getByLabelText("Value");
    value.focus();
    await u.keyboard("{Enter}{Enter}");
    await vi.waitFor(() => expect(posts.length).toBeGreaterThan(0));
    expect(posts).toHaveLength(1);
  });
});
