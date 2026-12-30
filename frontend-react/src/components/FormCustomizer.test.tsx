// QA 12-13 bug 17: with no job type the job form posted to /forms/types/undefined/fields.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const get = vi.fn(async (_url: string): Promise<any> => ({ items: [], suggestions: [] }));
const post = vi.fn(), put = vi.fn(async (..._a: unknown[]) => ({}));
vi.mock("../api/client", () => ({ api: { get: (u: string) => get(u), post: (...a: unknown[]) => post(...a), put: (...a: unknown[]) => put(...a), del: vi.fn() } }));

import FormCustomizer from "./FormCustomizer";

beforeEach(() => { get.mockClear(); post.mockClear(); put.mockClear(); });

describe("FormCustomizer without a job type", () => {
  it("asks for a job type first and never loads or posts to an undefined type", async () => {
    render(<FormCustomizer form="order" typeId={undefined} />);
    expect(await screen.findByText("Create a job type first")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /add the first one/i })).toBeNull();
    expect(get.mock.calls.some(([u]) => String(u).includes("undefined"))).toBe(false);
    expect(post).not.toHaveBeenCalled();
  });

  it("still loads the form when a job type is chosen", async () => {
    render(<FormCustomizer form="order" typeId="t1" />);
    await screen.findByRole("button", { name: /add the first one/i });
    expect(get).toHaveBeenCalledWith("/forms/layout?form=order&type_id=t1");
  });
});

describe("the notice that jobs will need a customer", () => {
  const item = (key: string, label: string) => ({ ref: `sys:${key}`, kind: "system", key, label, visible: true, required: false, require: "" });
  const sent = () => (put.mock.calls.at(-1)![1] as any).items.find((i: any) => i.ref === "sys:client");

  it("changing another field leaves Customer undecided; choosing Optional is the shop's own answer", async () => {
    get.mockImplementation(async (u: string) => (u.startsWith("/forms/layout") ? { items: [item("client", "Customer"), item("complaint", "Problem")], suggestions: [], customer_required_from: "2027-01-13" } : { items: [] }));
    const u = userEvent.setup();
    render(<FormCustomizer form="order" typeId="t1" />);
    await u.click(await screen.findByText("Problem")); await u.click(screen.getByRole("button", { name: "At intake" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(sent()).toEqual({ ref: "sys:client", visible: true });
    await u.click(screen.getByText("Customer")); await u.click(screen.getByRole("button", { name: "Optional" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(sent()).toEqual({ ref: "sys:client", visible: true, required: "" });
  });
});
