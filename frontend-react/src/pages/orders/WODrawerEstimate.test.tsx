// An open estimate says whether the customer can approve it yet, and converting one they haven't
// approved needs a clear yes.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$" }, can: () => true, fmt: (n: number) => `$${n}` }), hasFeature: () => true }));
import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const st = (key: string, name: string, status_group: string, shows_accept = false) => ({ id: key, key, name, status_group, shows_accept, color: "#4f8ef7", sort_order: 1 });
const statuses = [st("est_draft", "Draft", "new"), st("est_sent", "Sent", "ready", true)];
let order: any, posts: string[];
beforeEach(() => {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts.push(url);
      if (url.endsWith("/send-estimate")) { order = { ...order, status: "est_sent" }; return reply({ ok: true }); }
      if (url.endsWith("/public-link")) { order = { ...order, status: "est_sent", estimate_shared_revision: 1 }; return reply({ token: "tk", path: "/track/tk" }); }
      return reply({ ok: true, order_id: "e1" });
    }
    if (url.includes("/documents/render/e1/")) { order = { ...order, status: "est_sent", estimate_shared_revision: 1 }; return reply({ html: "<p>Approve online</p>" }); }
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/documents/templates")) return reply({ items: [{ id: "t1", name: "Work order receipt", doc_type: "work_order", is_default: true }, { id: "t2", name: "Estimate", doc_type: "estimate", is_default: true }] });
    if (/\/orders\/e1$/.test(url)) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = async (extra: object = {}) => {
  order = { id: "e1", order_number: "E-00001", is_estimate: true, status: "est_draft", lines: [], total: 0, updated_at: "v1", client: { id: "c1", name: "Ana Ruiz" }, ...extra };
  // Opened from a link, the drawer starts with the id alone: everything else comes from the server.
  render(<MemoryRouter><WODrawer order={{ id: "e1" } as any} onClose={() => {}} /></MemoryRouter>);
  await screen.findByRole("button", { name: "Convert to work order" });
  return userEvent.setup();
};
const DRAFT = "Not sent yet. The customer can approve it once you send it or copy its link.";

describe("an open estimate", () => {
  it("a draft says it isn't sent, and sending it moves it on", async () => {
    const u = await show();
    expect(await screen.findByText(DRAFT)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Send estimate" }));
    expect(await screen.findByText("The customer can approve it from their tracking link.")).toBeInTheDocument();
    expect(screen.queryByText(DRAFT)).toBeNull();
  });

  it("copying the link shares it", async () => {
    const u = await show(); await screen.findByText(DRAFT);
    await u.click(screen.getByRole("button", { name: "More actions" }));
    await u.click(await screen.findByRole("menuitem", { name: /tracking link/i }));
    expect(await screen.findByText("Link copied. The customer can approve from it.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(DRAFT)).toBeNull());
  });

  it("a new version says it still has to be sent", async () => {
    await show({ status: "est_sent", estimate_revision: 2, estimate_shared_revision: 1 });
    expect(await screen.findByText("Revision 2 not sent yet. The customer can approve it once you send it or copy its link.")).toBeInTheDocument();
  });

  it("one shared earlier can be approved in any open status", async () => {
    await show({ estimate_shared_revision: 1 });
    expect(await screen.findByText("The customer can approve it from their tracking link.")).toBeInTheDocument();
  });

  it("prints as an estimate, and shows that the customer can answer the printed one", async () => {
    const u = await show(); await screen.findByText(DRAFT);
    await u.click(await screen.findByRole("button", { name: "Print estimate" }));
    expect(await screen.findByText("The customer can approve it from their tracking link.")).toBeInTheDocument();
    expect(screen.queryByText(DRAFT)).toBeNull();
  });

  it.each([
    [{}, "The customer hasn't approved this estimate", "It hasn't been sent to Ana Ruiz yet."],
    [{ status: "est_sent" }, "The customer hasn't approved this estimate", "Ana Ruiz hasn't answered yet."],
    [{ status: "est_sent", estimate_decline_reason: "Too much" }, "The customer declined this estimate", 'Ana Ruiz declined it: "Too much".'],
  ])("warns before converting %j", async (extra, title, why) => {
    const u = await show(extra);
    await screen.findByRole("button", { name: "Print estimate" });
    if (!("status" in extra)) await screen.findByText(DRAFT);
    await u.click(screen.getByRole("button", { name: "Convert to work order" }));
    const ask = await screen.findByRole("alertdialog");
    expect(ask).toHaveTextContent(title); expect(ask).toHaveTextContent(why);
    await u.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(posts.some((p) => p.endsWith("/convert"))).toBe(false);
    await u.click(screen.getByRole("button", { name: "Convert to work order" }));
    await u.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Convert anyway" }));
    await waitFor(() => expect(posts.some((p) => p.endsWith("/convert"))).toBe(true));
  });

  it("an approved one converts with the plain question", async () => {
    const u = await show({ status: "est_sent", estimate_approved_at: "2026-12-30T10:00:00Z" });
    await screen.findByText("The customer approved this estimate.");
    await u.click(screen.getByRole("button", { name: "Convert to work order" }));
    const ask = await screen.findByRole("alertdialog");
    expect(ask).not.toHaveTextContent("anyway");
    expect(within(ask).getByRole("button", { name: "Convert" })).toBeInTheDocument();
  });
});
