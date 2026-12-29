// QA 12-18 M8: the new-job form's total is the saved job's total. With a customer picked, the
// lines are priced by the server's /orders/price-preview (the same discount rules creating the job
// uses), and the customer's standing discount shows as its own line above the total.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => true, me: null }), hasFeature: () => false }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));

import CreateOrderDrawer from "./CreateOrderDrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let previews: any[] = [];
let priceLevel = false;   // the customer's price level is above list: the server's discount is negative

beforeEach(() => {
  previews = []; priceLevel = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/assets/generate-serial") return { ok: true, status: 200, headers: new Headers(), json: async () => ({ serial: "DEV-000001" }), text: async () => "" } as Response;
    if (init?.method === "POST" && url === "/api/orders/price-preview") {
      const body = JSON.parse(String(init.body));
      previews.push(body);
      const sub = body.lines.reduce((s: number, l: any) => s + l.unit_price, 0);
      const disc = priceLevel ? -300 : sub >= 2200 ? 180 : 0;
      return reply({ subtotal: sub, discount: disc, total: sub - disc, lines: [] });
    }
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function twoLines(client: { id: string; name: string } | null) {
  const u = userEvent.setup();
  render(<MemoryRouter><CreateOrderDrawer prefillClient={client} onClose={() => {}} onCreated={() => {}} /></MemoryRouter>);
  await u.click(screen.getByRole("button", { name: "Generate" }));   // an item always has a number
  await screen.findByDisplayValue("DEV-000001");
  await u.click(await screen.findByRole("button", { name: /Next: services and products/ }));
  await u.click(screen.getByRole("button", { name: "Add a line of your own" }));
  await u.click(screen.getByRole("button", { name: "Add a line of your own" }));
  const [a, b] = screen.getAllByRole("spinbutton");
  await u.clear(a); await u.type(a, "400");
  await u.clear(b); await u.type(b, "1800");
  return u;
}

const totals = () => screen.getByRole("group", { name: "Totals" });

describe("CreateOrderDrawer total with the customer's discount", () => {
  it("shows the customer's discount as its own line and the total the job will save with", async () => {
    await twoLines({ id: "c1", name: "Neha" });
    await waitFor(() => expect(within(totals()).getByText("Customer discount")).toBeInTheDocument());
    expect(within(totals()).getByText(/−.*180/)).toBeInTheDocument();
    expect(within(totals()).getByText(/2,200/)).toBeInTheDocument();     // subtotal
    expect(within(totals()).getByText(/2,020/)).toBeInTheDocument();     // total
    const last = previews.at(-1);
    expect(last.client_id).toBe("c1");
    expect(last.lines.map((l: any) => [l.kind, l.unit_price])).toEqual([["service", 400], ["service", 1800]]);
  });

  it("with no customer, asks nothing and the total is the sum of the lines", async () => {
    await twoLines(null);
    await waitFor(() => expect(within(totals()).getAllByText(/2,200/)).toHaveLength(2));
    expect(within(totals()).queryByText("Customer discount")).not.toBeInTheDocument();
    expect(previews).toEqual([]);
  });

  it("a price level above list shows as its own line and the higher total the job will save with", async () => {
    priceLevel = true;
    await twoLines({ id: "c1", name: "Neha" });
    await waitFor(() => expect(within(totals()).getByText("Customer price level")).toBeInTheDocument());
    expect(within(totals()).getByText(/\+.*300/)).toBeInTheDocument();
    expect(within(totals()).getByText(/2,500/)).toBeInTheDocument();
    expect(within(totals()).queryByText("Customer discount")).not.toBeInTheDocument();
  });

  // r3-qa-01: a price box that shows "0" must select its contents on focus, so the first digit
  // replaces the 0 (typing 45 reads 45, not 450). Then typing "45" leaves the line at 45.
  it("a price box selects its '0' on focus so a typed 45 reads 45, not 450", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><CreateOrderDrawer prefillClient={null} onClose={() => {}} onCreated={() => {}} /></MemoryRouter>);
    await u.click(screen.getByRole("button", { name: "Generate" }));   // an item always has a number
    await screen.findByDisplayValue("DEV-000001");
    await u.click(await screen.findByRole("button", { name: /Next: services and products/ }));
    await u.click(screen.getByRole("button", { name: "Add a line of your own" }));
    const price = screen.getByRole("spinbutton") as HTMLInputElement;
    const select = vi.spyOn(price, "select");
    fireEvent.focus(price);
    expect(select).toHaveBeenCalled();
    await u.clear(price);
    await u.type(price, "45");
    expect(price.value).toBe("45");   // not "450"
  });
});
