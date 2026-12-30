// Re-check 24 Dec 2026: a payroll-only role saw New product, Categories, Edit/Duplicate and New job kit
// on Catalog, and the server refused every one (products and categories need "Manage inventory", job
// kits "Manage job kits" + "Manage company settings"). Hidden, like every right a role lacks.
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const state = vi.hoisted(() => ({ me: null as any, products: [] as any[], bundles: [] as any[] }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ me: state.me, loading: false, can: (c?: string) => real.canPerm(state.me, c), fmt: String, refresh: async () => {} }) };
});
import { Products, Bundles } from "../company/CompanyHub";

const PAYROLL_ONLY = { is_owner: false, permissions: { can_manage_inventory: false, can_manage_bundles: false, can_manage_settings: false,
  can_create_products: false, can_edit_products: false } };
const STOCK_KEEPER = { is_owner: false, permissions: { can_manage_inventory: true, can_manage_bundles: true, can_manage_settings: true } };
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  state.products = []; state.bundles = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/catalog/products")) return reply({ items: state.products });
    if (url.startsWith("/api/bundles")) return reply({ items: state.bundles });
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const renderIt = (el: JSX.Element) => render(<MemoryRouter>{el}</MemoryRouter>);

describe("Catalog → Products without Manage inventory", () => {
  it("shows no New product, Categories or Import, and the empty state offers nothing to add", async () => {
    state.me = PAYROLL_ONLY;
    renderIt(<Products onOpen={vi.fn()} />);
    expect(await screen.findByText("No products yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New product/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Categories/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Import/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Add one/)).not.toBeInTheDocument();
  });
  it("lists products but has no Edit or Duplicate menu", async () => {
    state.me = PAYROLL_ONLY; state.products = [{ id: "p1", name: "Screen", sell_price: 10 }];
    renderIt(<Products onOpen={vi.fn()} />);
    expect(await screen.findByText("Screen")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /More actions for Screen/ })).not.toBeInTheDocument();
  });
  it("keeps every button for a role with the right, in the same order", async () => {
    state.me = STOCK_KEEPER; state.products = [{ id: "p1", name: "Screen", sell_price: 10 }];
    renderIt(<Products onOpen={vi.fn()} />);
    expect(await screen.findByText("Screen")).toBeInTheDocument();
    const names = screen.getAllByRole("button").map((b) => b.textContent?.trim()).filter((t) => /New product|Import|Categories/.test(t || ""));
    expect(names).toEqual(["New product", "Import", "Categories"]);
    fireEvent.click(screen.getByRole("button", { name: /More actions for Screen/ }));
    expect(await screen.findByText("Edit")).toBeInTheDocument();
    expect(screen.getByText("Duplicate")).toBeInTheDocument();
  });
  it("shows the empty-state New product for a role with the right", async () => {
    state.me = STOCK_KEEPER;
    renderIt(<Products onOpen={vi.fn()} />);
    expect(await screen.findByText("No products yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /New product/ })).toHaveLength(2);
  });
});

describe("Catalog → Job kits without Manage job kits", () => {
  it("shows no New job kit, Import or Categories, and the empty state offers nothing", async () => {
    state.me = PAYROLL_ONLY;
    renderIt(<Bundles onOpen={vi.fn()} />);
    expect(await screen.findByText(/No job kits yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /job kit/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Import/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Categories/ })).not.toBeInTheDocument();
  });
  it("keeps New job kit, Import and Categories for a role with the rights", async () => {
    state.me = STOCK_KEEPER;
    renderIt(<Bundles onOpen={vi.fn()} />);
    expect(await screen.findByText(/No job kits yet/)).toBeInTheDocument();
    const names = screen.getAllByRole("button").map((b) => b.textContent?.trim());
    expect(names.slice(0, 3)).toEqual(["New job kit", "Import", "Categories"]);
    expect(screen.getByRole("button", { name: /Create your first job kit/ })).toBeInTheDocument();
  });
});
