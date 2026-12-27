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

// A closed job, for a role without "Edit the closed ticket": the menu is greyed with the reason
// before any click. Moving it on between closed statuses stays open, as on the server.
describe("StatusControl on a closed job the role can't reopen", () => {
  const closed = [
    ...statuses,
    { id: "s5", key: "collected", name: "Collected", status_group: "closed", sort_order: 5, is_terminal: true },
  ];

  it("greys the pill with the reason when there's nowhere it may go", () => {
    const onChange = vi.fn();
    render(<StatusControl statuses={statuses} currentKey="done" closedLock="You can't change a closed job" onChange={onChange} />);
    const pill = screen.getByRole("button", { name: /^Delivered/ });
    expect(pill).toBeDisabled();
    expect(pill).toHaveAttribute("title", "You can't change a closed job");
  });

  it("greys statuses that would reopen it, and keeps other closed statuses", async () => {
    const onChange = vi.fn();
    const u = userEvent.setup();
    render(<StatusControl statuses={closed} currentKey="done" closedLock="You can't change a closed job" onChange={onChange} />);
    await u.click(screen.getByRole("button", { name: /^Delivered/ }));
    const ready = screen.getByRole("button", { name: /^Ready/ });
    expect(ready).toBeDisabled();
    expect(ready).toHaveAttribute("title", "You can't change a closed job");
    await u.click(screen.getByRole("button", { name: /^Collected/ }));
    expect(onChange).toHaveBeenCalledWith("collected");
  });

  it("leaves the menu open to roles with the right", () => {
    render(<StatusControl statuses={statuses} currentKey="done" onChange={() => {}} />);
    expect(screen.getByRole("button", { name: /^Delivered/ })).toBeEnabled();
  });
});

// Review fix: the server counts a final status as closed whatever its group, so "Not collected"
// (group "dropped", final) stays open from a closed job.
describe("StatusControl closed lock and final statuses", () => {
  it("keeps a final status in another group open", async () => {
    const withDropped = [
      ...statuses,
      { id: "s6", key: "dropped", name: "Not collected", status_group: "dropped", sort_order: 6, is_terminal: true },
    ];
    const u = userEvent.setup();
    render(<StatusControl statuses={withDropped} currentKey="done" closedLock="You can't change a closed job" onChange={() => {}} />);
    await u.click(screen.getByRole("button", { name: /^Delivered/ }));
    expect(screen.getByRole("button", { name: /^Not collected/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /^Ready/ })).toBeDisabled();
  });
});
