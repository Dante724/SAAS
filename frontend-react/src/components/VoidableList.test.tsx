import { expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

vi.mock("../context/Me", () => ({ useMe: () => ({ can: () => false }) }));
vi.mock("../lib/shopTime", () => ({ fmtShop: () => "", useShopClock: () => ({ tz: "UTC" }) }));
import VoidableList from "./VoidableList";

it("cuts pages from a list that comes whole", async () => {
  const all = Array.from({ length: 60 }, (_, i) => ({ id: `${i}`, title: `S-${i}`, amount: 1 }));
  render(<VoidableList load={async () => all} deletePath={(id) => id} perm="x" noun="sale" empty="None" onFlash={() => {}} />);
  expect(await screen.findByText("S-0")).toBeTruthy();
  expect(screen.queryByText("S-50")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /next/i }));
  expect(await screen.findByText("S-59")).toBeTruthy();
  expect(screen.queryByText("S-0")).toBeNull();
});
