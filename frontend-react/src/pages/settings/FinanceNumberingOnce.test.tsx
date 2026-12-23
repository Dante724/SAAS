// Design audit 22 Dec 2026: the next invoice number showed three times (a summary tile, the
// numbering row and the preview). It now shows in the numbering row and on the preview only.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));
import FinanceNumbering from "./FinanceNumbering";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/settings/numbering")) return reply({ items: [{ doc_type: "invoice", template: "INV-{C:5}", next_value: 42 }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Finance & numbering", () => {
  it("shows the next invoice number twice at most: its own row and the preview, no summary tile", async () => {
    const { container } = render(<FinanceNumbering currency="₹" shop={{ name: "Fix-It" }} />);
    await within(container).findByLabelText("Invoice preview");
    await vi.waitFor(() => expect(within(container).getAllByText("INV-00042").length).toBeGreaterThan(0));
    expect(within(container).getAllByText("INV-00042").length).toBeLessThanOrEqual(2);
    expect(screen.queryByText("Next invoice")).toBeNull();
  });
});
