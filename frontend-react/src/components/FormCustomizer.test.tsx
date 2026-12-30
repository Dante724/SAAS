// QA 12-13 bug 17: with no job type the job form posted to /forms/types/undefined/fields.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

const get = vi.fn(async (_url: string) => ({ items: [], suggestions: [] }));
const post = vi.fn();
vi.mock("../api/client", () => ({ api: { get: (u: string) => get(u), post: (...a: unknown[]) => post(...a), put: vi.fn(), del: vi.fn() } }));

import FormCustomizer from "./FormCustomizer";

beforeEach(() => { get.mockClear(); post.mockClear(); });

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
