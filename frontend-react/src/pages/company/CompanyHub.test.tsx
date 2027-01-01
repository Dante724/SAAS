// Home's shell: a role that opens elsewhere lands there on sign-in, but a click on Home shows
// Home; and "In your accounts" (switched on in Customize) names a till left out of the figure.
// What each role sees on Home itself is covered in pages/home/HomePage.test.tsx.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const who = vi.hoisted(() => ({ home: "/" as string | null }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<typeof import("../../context/Me")>();
  return { ...real, useMe: () => ({ loading: false, refresh: async () => {}, fmt: String, can: () => true, me: { is_owner: true, permissions: {}, home_route: who.home, billing: { features: ["reports", "inventory", "time_clock"] } } }) };
});

import CompanyHub from "./CompanyHub";
import { setCurrencySymbol } from "../orders/types";

const common = { period: "month", from: "2027-01-01", to: "2027-01-21", previous: { from: "2026-12-01", to: "2026-12-21" }, covers: "shop" };
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let accounts: unknown, layout: unknown;
beforeEach(() => {
  localStorage.clear(); sessionStorage.clear(); setCurrencySymbol("$"); who.home = "/"; layout = { v: 1, shown: ["accounts"] };
  accounts = { total: 5200, cash: 1200, bank: 4000, unconverted: [{ code: "CHF", amount: 1000 }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/home/overview")) return reply({ ...common, sentence: null, measures: [], jobs: { waiting_to_start: 1, in_progress: 2, ready: 3, urgent: 0, stages: [] }, accounts });
    if (url.includes("/reports/home-feed")) return reply({ ok: true, items: [] });
    if (url.includes("/prefs/")) return reply({ value: layout });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());
const app = (entries = ["/"]) => render(
  <MemoryRouter initialEntries={entries}>
    <Routes>
      <Route path="/" element={<CompanyHub />} />
      <Route path="/my-work" element={<div>My work page <Link to="/">Home</Link></div>} />
    </Routes>
  </MemoryRouter>);

describe("Home: In your accounts", () => {
  it("names a till with no exchange rate that is left out of the figure", async () => {
    app();
    expect(await screen.findByText("In your accounts")).toBeTruthy();
    expect(screen.getByText("$5,200")).toBeTruthy();
    expect(screen.getByText(/Not included, no exchange rate: CHF 1,000\. Add a rate in Settings › Currencies\./)).toBeTruthy();
  });
  it("says nothing extra when every till is counted", async () => {
    accounts = { total: 5200, cash: 1200, bank: 4000, unconverted: [] };
    app();
    await screen.findByText("In your accounts");
    expect(screen.queryByText(/Not included/)).toBeNull();
  });
  it("is off until switched on", async () => {
    layout = { v: 1 };
    app();
    await screen.findByText("Ready for pickup");
    expect(screen.queryByText("In your accounts")).toBeNull();
  });
});

describe("Home: where a role lands", () => {
  it("opens the role's own first page on sign-in, and Home when Home is clicked", async () => {
    const u = userEvent.setup();
    who.home = "/my-work";
    app();
    expect(await screen.findByText(/My work page/)).toBeTruthy();
    await u.click(screen.getByRole("link", { name: "Home" }));
    expect(await screen.findByText("Ready for pickup")).toBeTruthy();       // Home stays: no bounce back
    expect(screen.queryByText(/My work page/)).toBeNull();
  });
  it("shows Home straight away to a role that opens on Home", async () => {
    app();
    expect(await screen.findByText("Ready for pickup")).toBeTruthy();
  });
});
