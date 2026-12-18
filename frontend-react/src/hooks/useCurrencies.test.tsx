// QA low #10 (review): the currency list stays with "View finance"; a role without it doesn't ask
// (no hidden 403) and gets no currency choice.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";

let denied: string[] = [];
vi.mock("../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: { id: "e1", permissions: {} } }) }));

import { useCurrencies } from "./useCurrencies";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let urls: string[] = [];
beforeEach(() => {
  urls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    return reply({ base: { code: "INR", symbol: "₹" }, items: [{ code: "USD", symbol: "$", rate: 83 }] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied = []; });

describe("useCurrencies", () => {
  it("doesn't ask without View finance, and offers no currency choice", async () => {
    denied = ["can_view_finance"];
    const { result } = renderHook(() => useCurrencies());
    await new Promise((r) => setTimeout(r, 20));
    expect(urls.filter((u) => u.includes("/finance/currencies"))).toEqual([]);
    expect(result.current.multi).toBe(false);
  });

  it("loads the list with the right", async () => {
    const { result } = renderHook(() => useCurrencies());
    await waitFor(() => expect(result.current.multi).toBe(true));
  });
});
