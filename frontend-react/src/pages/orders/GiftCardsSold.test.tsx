// QA 12-13 bug 14: a gift card could only be issued free (as a promotion): the form never sent the
// account the customer's money went into. "Paid by" picks the cashbox; "Free" stays as a choice.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const who = vi.hoisted(() => ({ denied: [] as string[], accounts: "ok" as "ok" | "fail" | "hang" }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", permissions: {} }, can: (c?: string) => !c || !who.denied.includes(c) }) }));

import GiftCardsSection from "./GiftCardsSection";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let posts: { body: any; key: string | null }[] = [];
beforeEach(() => {
  posts = []; who.denied = []; who.accounts = "ok";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"); const method = init?.method || "GET";
    if (u.pathname === "/api/cash/accounts" && who.accounts === "hang") return new Promise<Response>(() => {});
    if (u.pathname === "/api/cash/accounts" && who.accounts === "fail") return reply({ detail: "Server error" }, 500);
    if (u.pathname === "/api/cash/accounts") return reply({ items: [{ id: "a-cash", name: "Front till", payment_option: "cash" }, { id: "a-card", name: "Card reader", payment_option: "card" }] });
    if (u.pathname === "/api/giftcards" && method === "GET") return reply({ items: [] });
    if (u.pathname === "/api/giftcards" && method === "POST") {
      posts.push({ body: JSON.parse(String(init!.body)), key: new Headers(init?.headers as any).get("Idempotency-Key") });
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

  it("without the settings right, Free is greyed with the reason", async () => {
    who.denied = ["can_manage_settings"];
    const u = userEvent.setup();
    await fill(u);
    const free = within(section()).getByRole("option", { name: /free/i }) as HTMLOptionElement;
    expect(free.disabled).toBe(true);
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
});
