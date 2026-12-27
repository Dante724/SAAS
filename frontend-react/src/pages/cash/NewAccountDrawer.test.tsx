import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const put = vi.fn().mockResolvedValue({});
const post = vi.fn().mockResolvedValue({});
vi.mock("../../components/Shell", () => ({ M: () => null, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../api/client", () => ({ api: {
  get: vi.fn().mockResolvedValue({ base: { code: "USD", symbol: "$" }, items: [] }),
  put: (...a: any[]) => put(...a), post: (...a: any[]) => post(...a) } }));

import NewAccountDrawer from "./NewAccountDrawer";

describe("cashbox Access tab", () => {
  beforeEach(() => { put.mockClear(); post.mockClear(); });

  it("shows what the cashbox allows and saves the change", async () => {
    const u = userEvent.setup();
    render(<NewAccountDrawer edit={{ id: "a1", name: "Safe", allowed_actions: ["balance", "income", "transfer_out"] }}
      onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("tab", { name: "Access" }));
    expect(screen.getByLabelText("View the cashbox balance")).toBeChecked();
    expect(screen.getByLabelText("View cashbox transactions")).not.toBeChecked();
    expect(screen.getByLabelText("Expense")).not.toBeChecked();
    await u.click(screen.getByLabelText("Expense"));
    await u.click(screen.getByRole("button", { name: "Save changes" }));
    expect(put).toHaveBeenCalledWith("/cash/accounts/a1", expect.objectContaining({
      allowed_actions: ["balance", "income", "expense", "transfer_out"] }));
  });

  it("a new cashbox allows everything", async () => {
    const u = userEvent.setup();
    render(<NewAccountDrawer onClose={() => {}} onSaved={() => {}} />);
    await u.type(screen.getByPlaceholderText("e.g. Main Register"), "Till");
    await u.click(screen.getByRole("button", { name: "Create" }));
    expect(post).toHaveBeenCalledWith("/cash/accounts", expect.objectContaining({
      allowed_actions: ["balance", "transactions", "income", "transfer_in", "expense", "transfer_out"] }));
  });
});
