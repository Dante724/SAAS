import { afterEach, describe, expect, it, vi } from "vitest";

const printed: string[] = [];
vi.mock("../../lib/safeHtml", () => ({ printHtmlInFrame: (h: string) => { printed.push(h); } }));
import { printTicket } from "./ticket";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
afterEach(() => vi.unstubAllGlobals());

describe("printTicket", () => {
  it("tells the server it is a real print for this job, so an estimate's link on paper counts as given", async () => {
    const sent: any[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== "POST") return reply({ items: [{ id: "t", name: "Ticket", doc_type: "work_order", body_html: "<p/>" }] });
      sent.push(JSON.parse(String(init.body))); return reply({ html: "<p>1</p>" });
    }));
    await printTicket("o1");
    expect(sent).toEqual([expect.objectContaining({ order_id: "o1", printed: true })]);
    expect(printed).toEqual(["<p>1</p>"]);
  });
});
