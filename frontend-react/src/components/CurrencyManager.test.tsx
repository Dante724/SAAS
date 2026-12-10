// F10: changing currencies and rates needs "Manage currencies and rates" (can_manage_currencies).
// Without it the controls are greyed, not hidden (owner rule); the rate history stays open.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

const perms = { deny: new Set<string>() };
vi.mock("../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false }) }));
const get = vi.fn();
vi.mock("../api/client", () => ({ api: { get: (...a: any[]) => get(...a), post: vi.fn(), patch: vi.fn(), del: vi.fn() } }));
vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import CurrencyManager from "./CurrencyManager";

const LIST = { base: { code: "USD", symbol: "$", position: "before" },
  items: [{ id: "c1", code: "VND", symbol: "₫", position: "after", rate: 0.00003931, in_use: false }] };

beforeEach(() => { perms.deny.clear(); get.mockReset(); get.mockResolvedValue(LIST); });

describe("CurrencyManager", () => {
  it("greys add, edit and delete without the right, and keeps the history open", async () => {
    perms.deny.add("can_manage_currencies");
    render(<CurrencyManager />);
    expect(await screen.findByText("VND")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Add currency/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Delete" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByDisplayValue("₫") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Rate history" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("says why in visible text, not only a hover tooltip", async () => {
    perms.deny.add("can_manage_currencies");
    render(<CurrencyManager />);
    const note = await screen.findByRole("note");
    expect(note.textContent).toBe("Changing currencies and rates needs the “Manage currencies and rates” permission. Ask the owner to add it to your role. You can still see each rate’s history.");
  });

  it("greyed symbol and rate inputs use the muted disabled look, not the white editable one", async () => {
    perms.deny.add("can_manage_currencies");
    render(<CurrencyManager />);
    for (const el of [await screen.findByDisplayValue("₫"), screen.getByDisplayValue("0.00003931")]) {
      expect(el.className).toMatch(/disabled:bg-slate-50/);
      expect(el.className).toMatch(/disabled:opacity-50/);   // one disabled fade across the card
      expect(el.className).toMatch(/disabled:cursor-not-allowed/);
    }
  });

  it("reads the rate line as one sentence with the home currency in it", async () => {
    render(<CurrencyManager />);
    expect(await screen.findByText("VND")).toBeTruthy();
    const p = screen.getByText(/The rate is what 1 unit is worth in/);
    expect(p.textContent).not.toMatch(/is ;|in \./);
    expect(p.children.length).toBe(0);   // a single text run, no inline span
  });

  it("shows no lock note with the right", async () => {
    render(<CurrencyManager />);
    expect(await screen.findByText("VND")).toBeTruthy();
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("leaves everything usable with the right, and shows the rate's full precision", async () => {
    render(<CurrencyManager />);
    expect(await screen.findByText("VND")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Add currency/ }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Delete" }) as HTMLButtonElement).disabled).toBe(false);
    const rate = screen.getByDisplayValue("0.00003931") as HTMLInputElement;
    expect(rate.step).toBe("any");     // F6: no 6-decimal step on the rate input
  });
});
