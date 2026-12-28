import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import AddCredit from "./AddCredit";

const added = vi.fn();
let post: any;
beforeEach(() => {
  added.mockReset();
  vi.spyOn(api, "get").mockResolvedValue({ items: [{ id: "a1", name: "Front till", payment_option: "cash" }] } as any);
  post = vi.spyOn(api, "post").mockResolvedValue({} as any);
  render(<AddCredit clientId="c1" onAdded={added} onCancel={() => {}} />);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const fill = async (into?: string) => {
  await screen.findByRole("option", { name: "Front till" });
  fireEvent.change(screen.getByLabelText("Credit amount"), { target: { value: "25" } });
  if (into) fireEvent.change(screen.getByLabelText("Where the money went"), { target: { value: into } });
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
};

it("asks where the money went before adding credit", async () => {
  await fill();
  expect((await screen.findByRole("alert")).textContent).toContain("Choose where the money went");
  expect(post).not.toHaveBeenCalled();
});

it("puts the money in the chosen cashbox", async () => {
  await fill("a1");
  await waitFor(() => expect(added).toHaveBeenCalled());
  expect(post).toHaveBeenCalledWith("/clients/c1/balance", expect.objectContaining({ kind: "advance", amount: 25, account_id: "a1" }));
});

it("adds credit with no money received", async () => {
  await fill("none");
  await waitFor(() => expect(added).toHaveBeenCalled());
  expect(post).toHaveBeenCalledWith("/clients/c1/balance", expect.objectContaining({ account_id: null }));
});
