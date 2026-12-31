// A reply from the phone is for the customer the job screen showed when the sheet opened: that id goes
// with it, so the server can refuse it when the job is for someone else by then.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1" }, can: () => false }) }));
const toast = vi.fn();
vi.mock("../lib/useGo", () => ({ useToast: () => toast }));
import MessageSheet from "./MessageSheet";

let posts: any[] = [];
beforeEach(() => {
  posts = []; toast.mockClear(); Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    const post = init?.method === "POST";
    if (post) posts.push(JSON.parse(String(init!.body)));
    const body = post ? { detail: "This job is for a different customer now, so your message wasn't sent." } : { items: [] };
    return { ok: !post, status: post ? 409 : 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) };
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("replying from the phone", () => {
  it("names the customer it was opened for, even if the job changes behind it, and keeps refused words", async () => {
    const u = userEvent.setup();
    const sheet = (customerId: string) => <MessageSheet open onClose={() => {}} orderId="o1" customerId={customerId} onRead={() => {}} />;
    const view = render(sheet("c1"));
    await u.type(await screen.findByRole("textbox"), "Hi Ananya");
    view.rerender(sheet("c2"));
    await u.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: "Reply not sent", body: expect.stringContaining("different customer") })));
    expect(posts).toEqual([{ body: "Hi Ananya", client_id: "c1" }]);
    expect(screen.getByRole("textbox")).toHaveValue("Hi Ananya");
  });
});
