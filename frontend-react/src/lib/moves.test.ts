// Cards moved by hand: in order, only the last move reports back, and a refusal goes to the last saved state.
import { expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { useMoves } from "./moves";

type Card = { id: string; at: string };
const card = (at: string): Card => ({ id: "a", at });
const held = () => { let ok!: (c: Card) => void, no!: (e: Error) => void; const p = new Promise<Card>((r, j) => { ok = r; no = j; }); return { p, ok, no }; };

it("sends quick moves one after the other and reports only the last", async () => {
  const { result } = renderHook(() => useMoves<Card>());
  const one = held(), two = held(), send2 = vi.fn(() => two.p), settled = vi.fn();
  result.current.run(card("new"), () => one.p, settled);
  result.current.run(card("b"), send2, settled);
  await Promise.resolve(); expect(send2).not.toHaveBeenCalled();
  one.ok(card("b")); await vi.waitFor(() => expect(send2).toHaveBeenCalled());
  expect(settled).not.toHaveBeenCalled(); expect(result.current.busy()).toBe(true);
  two.ok(card("c")); await vi.waitFor(() => expect(settled).toHaveBeenCalledTimes(1));
  expect(settled).toHaveBeenCalledWith(card("c"), undefined); expect(result.current.busy()).toBe(false);
});
it("goes back to what the server last saved, not to a move it never made", async () => {
  const { result } = renderHook(() => useMoves<Card>());
  const settled = vi.fn(), no = () => Promise.reject(new Error("No"));
  result.current.run(card("new"), no, settled);
  result.current.run(card("b"), no, settled);
  await vi.waitFor(() => expect(settled).toHaveBeenCalledTimes(1));
  expect(settled.mock.calls[0][0]).toEqual(card("new")); expect(settled.mock.calls[0][1].message).toBe("No");
});
