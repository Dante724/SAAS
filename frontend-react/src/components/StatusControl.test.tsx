// The status menu's search finds every status whose name matches, the suggested next one
// included, and says "No match" when nothing does.
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import StatusControl from "./StatusControl";

const statuses = [
  { id: "s1", key: "new", name: "New", status_group: "new", sort_order: 1 },
  { id: "s2", key: "repair", name: "In repair", status_group: "in_progress", sort_order: 2 },
  { id: "s3", key: "ready", name: "Ready", status_group: "ready", sort_order: 3 },
  { id: "s4", key: "done", name: "Delivered", status_group: "closed", sort_order: 4, is_terminal: true },
];

async function openMenu() {
  const u = userEvent.setup();
  render(<StatusControl statuses={statuses} currentKey="repair" onChange={() => {}} />);
  await u.click(screen.getByRole("button", { name: /^In repair/ }));
  return u;
}

describe("StatusControl search", () => {
  it("finds the suggested next status when you type its name", async () => {
    const u = await openMenu();
    await u.type(screen.getByLabelText("Filter statuses"), "Ready");
    expect(screen.getByRole("button", { name: /^Ready/ })).toBeInTheDocument();
    expect(screen.queryByText("No match")).not.toBeInTheDocument();
  });

  it("says No match when nothing matches", async () => {
    const u = await openMenu();
    await u.type(screen.getByLabelText("Filter statuses"), "zzz");
    expect(screen.getByText("No match")).toBeInTheDocument();
  });
});
