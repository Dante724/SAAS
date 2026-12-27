// Responsive shell (B3): below 900px the sidebar is replaced by a menu button that opens a
// slide-in nav drawer. jsdom has no layout, so the width itself is checked by
// e2e/responsive.spec.ts; this covers the drawer's behaviour and the class contract.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";

vi.mock("../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ can: () => true, me: { name: "Asha Rao", email: "asha@example.com" }, refresh: vi.fn() }) };
});

import Shell from "./Shell";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => { vi.stubGlobal("fetch", vi.fn(async () => reply({ items: [] }))); });
afterEach(() => vi.unstubAllGlobals());

const renderShell = () => render(<MemoryRouter><Shell title="Home"><p>Page body</p></Shell></MemoryRouter>);
const drawer = () => screen.getByRole("dialog", { name: "Main menu", hidden: true });

describe("Shell — narrow-screen navigation", () => {
  it("hides the desktop sidebar below 900px and shows a menu button there instead", () => {
    renderShell();
    const sidebar = screen.getAllByRole("navigation", { name: "Main menu" })[0].closest("aside")!;
    expect(sidebar.className).toMatch(/(^|\s)hidden(\s|$)/);
    expect(sidebar.className).toContain("min-[900px]:flex");
    expect(screen.getByRole("button", { name: "Open menu" }).className).toContain("min-[900px]:hidden");
  });

  it("opens the drawer from the menu button and closes it after picking a page", async () => {
    const u = userEvent.setup();
    renderShell();
    expect(drawer().closest("[aria-hidden]")).toHaveAttribute("aria-hidden", "true");
    await u.click(screen.getByRole("button", { name: "Open menu" }));
    expect(screen.getByRole("button", { name: "Open menu" })).toHaveAttribute("aria-expanded", "true");
    expect(drawer().closest("[aria-hidden]")).toHaveAttribute("aria-hidden", "false");
    await u.click(within(drawer()).getByRole("link", { name: /Work orders/ }));
    expect(drawer().closest("[aria-hidden]")).toHaveAttribute("aria-hidden", "true");
  });

  it("closes the drawer with Escape and with its close button", async () => {
    const u = userEvent.setup();
    renderShell();
    await u.click(screen.getByRole("button", { name: "Open menu" }));
    await u.keyboard("{Escape}");
    expect(drawer().closest("[aria-hidden]")).toHaveAttribute("aria-hidden", "true");
    await u.click(screen.getByRole("button", { name: "Open menu" }));
    await u.click(within(drawer()).getByRole("button", { name: "Close menu" }));
    expect(drawer().closest("[aria-hidden]")).toHaveAttribute("aria-hidden", "true");
  });
});

describe("Shell — bell", () => {
  it("opens a task notification on the task's panel", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(String(url).includes("/tech/notifications")
      ? { items: [{ id: "n1", title: "New task for you", body: "Chase supplier RMA", deep_link: "/tasks?task=t-77", read: true, created_at: "2026-11-11T09:00:00Z" }] }
      : { items: [] })));
    const u = userEvent.setup();
    let at = "";
    const Where = () => { at = useLocation().pathname + useLocation().search; return null; };
    render(<MemoryRouter><Shell title="Home"><Where /></Shell></MemoryRouter>);
    await u.click(screen.getByRole("button", { name: "Notifications" }));
    await u.click(await screen.findByText("New task for you"));
    expect(at).toBe("/tasks?task=t-77");
  });
});

describe("Shell — Help & support", () => {
  it("links to support from the account menu", async () => {
    const u = userEvent.setup();
    renderShell();
    await u.click(screen.getByRole("button", { name: "Account menu" }));
    const link = screen.getAllByRole("link", { name: /Help & support/ }).find((a) => a.textContent?.includes("hello@tekly.app"))!;
    expect(link).toHaveAttribute("href", "mailto:hello@tekly.app");
  });

  it("keeps a Help & support button in the top bar", () => {
    renderShell();
    expect(screen.getByRole("link", { name: "Help & support" })).toHaveAttribute("href", "mailto:hello@tekly.app");
  });
});

describe("Shell — scan box", () => {
  const Where = () => { const l = useLocation(); return <p data-testid="where">{l.pathname + l.search}</p>; };
  async function scan(answer: unknown) {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(String(url).includes("/scan/resolve") ? answer : { items: [] })));
    const u = userEvent.setup();
    render(<MemoryRouter><Shell title="Home"><Where /></Shell></MemoryRouter>);
    await u.click(screen.getByRole("button", { name: "Scan" }));
    await u.type(screen.getByPlaceholderText(/WO-00042/), "CODE{Enter}");
  }
  it("opens a scanned bin on the Bins tab", async () => {
    await scan({ matched: true, type: "bin", id: "b1", route: "/inventory?tab=bins", label: "A" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/inventory?tab=bins&open=b1"));
  });
  it("says why a job can't be opened", async () => {
    await scan({ matched: false, message: "This job is outside your access" });
    expect(await screen.findByText("This job is outside your access")).toBeInTheDocument();
  });
});
