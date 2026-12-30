import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn().mockResolvedValue({ items: [] }), post: vi.fn() } }));

import MarketingHub from "./MarketingHub";

describe("New campaign", () => {
  it("names every field, so screen readers and label clicks work", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><MarketingHub /></MemoryRouter>);
    await u.click(await screen.findByRole("button", { name: /New campaign/ }));
    expect(screen.getByLabelText("Campaign name")).toBeInTheDocument();
    expect(screen.getByLabelText("Channel")).toBeInTheDocument();
    expect(screen.getByLabelText("Send to")).toBeInTheDocument();
    expect(screen.getByLabelText("Message")).toBeInTheDocument();
    await u.selectOptions(screen.getByLabelText("Channel"), "email");
    expect(screen.getByLabelText("Email subject")).toBeInTheDocument();
  });
});
