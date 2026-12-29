// A deleted job's payments are crossed out (as Orderry); the refund that gave the money back says why.
import { it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import { InvoicesTab } from "./WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const payments = [
  { id: "p1", kind: "prepayment", method: "cash", amount: 100, cancelled: true, job_deleted: false },
  { id: "p2", kind: "refund", method: "cash", amount: 50, cancelled: false, job_deleted: true },
  { id: "p3", kind: "payment", method: "card", amount: 20, cancelled: false, job_deleted: false },
];
beforeEach(() => vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(url.includes("/invoices") ? { invoices: [], payments } : { items: [] }))));
afterEach(() => vi.unstubAllGlobals());

it("crosses out only the payments taken before the job was deleted", async () => {
  render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
  expect((await screen.findByText("Prepayment · cash")).tagName).toBe("S");
  expect(screen.getByText("(no longer counts, job deleted)")).toBeInTheDocument();
  expect(screen.getByText("Refund · cash, job deleted")).toBeInTheDocument();
  expect(screen.getByText("Payment · card").tagName).not.toBe("S");
});
