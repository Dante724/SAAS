// PR 360 read a "reasons" list the server never sends, so opening any unassigned job crashed the drawer.
import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import SuggestedTechs from "./SuggestedTechs";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
afterEach(() => vi.unstubAllGlobals());

it("shows the server's suggestions, only for listed technicians, and assigns on a click", async () => {
  const row = (employee_id: string, name: string, today_orders: number) => ({ employee_id, name, skills_matched: [], skills_missing: ["screens"], today_orders, today_minutes: 0, score: 50 });
  vi.stubGlobal("fetch", vi.fn(async () => reply({ suggestions: [row("e1", "Tess", 0), row("e2", "Olu", 2), row("e3", "Front desk", 0)], required_skills: ["screens"] })));
  const onPick = vi.fn();
  render(<SuggestedTechs orderId="o1" emps={[{ id: "e1" }, { id: "e2" }, { id: "e3", in_assignees: false }]} onPick={onPick} />);
  await userEvent.setup().click(await screen.findByRole("button", { name: /Tess/ }));
  expect(onPick).toHaveBeenCalledWith("e1");
  expect(screen.getByRole("button", { name: /Olu.*2 jobs today/ })).toBeTruthy();
  expect(screen.queryByText("Front desk")).toBeNull();
});
