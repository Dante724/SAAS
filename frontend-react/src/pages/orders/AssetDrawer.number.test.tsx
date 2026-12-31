// A new item without a number of its own: Generate shows the number at once, each tap a different one.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => true, me: null }), hasFeature: () => false }));
const sticker = vi.hoisted(() => ({ auto: vi.fn(async () => true) }));
vi.mock("../../lib/itemSticker", () => ({ autoPrintSticker: sticker.auto, printItemSticker: vi.fn() }));

import AssetDrawer from "./AssetDrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let bodies: any[] = [], given = 0;

beforeEach(() => {
  bodies = []; given = 0; sticker.auto.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/assets/generate-serial") return reply({ serial: `CAM-00000${++given}` });
    if (url === "/api/assets" && init?.method === "POST") { const b = JSON.parse(String(init.body)); bodies.push(b); return reply({ id: "a1", is_generated_serial: b.generate_number }); }
    if (url.startsWith("/api/forms/")) return { ...reply({}), ok: false, status: 404 } as Response;     // the standard form
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const start = async () => {
  const u = userEvent.setup();
  render(<MemoryRouter><AssetDrawer onClose={() => {}} /></MemoryRouter>);
  await u.click(screen.getByRole("button", { name: "Company" }));
  await u.click(await screen.findByRole("button", { name: "Generate" }));
  await screen.findByDisplayValue("CAM-000001");
  return u;
};

describe("AssetDrawer Generate", () => {
  it("shows a number, gives another on the next tap, and saves the one on screen", async () => {
    const u = await start();
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await screen.findByDisplayValue("CAM-000002");
    await u.click(screen.getByRole("button", { name: /^Create/ }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ serial: "CAM-000002", generate_number: true });
    expect(sticker.auto).toHaveBeenCalledWith("a1");
  });

  it("a number typed over it is the item's own", async () => {
    const u = await start();
    const field = screen.getByDisplayValue("CAM-000001");
    await u.clear(field); await u.type(field, "SN77");
    expect(screen.queryByRole("button", { name: "Generate" })).toBeNull();
    await u.click(screen.getByRole("button", { name: /^Create/ }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ serial: "SN77", generate_number: false });
  });
});
