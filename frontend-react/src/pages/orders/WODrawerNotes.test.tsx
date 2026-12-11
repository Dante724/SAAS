// Owner decision 2026-12-11: team notes replace "Manager notes" on the job screen. The bench notes
// and "Conclusion the customer sees" stay exactly as they were.
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import { NotesEditor } from "./WODrawer";
import { TeamNoteEntry } from "../../components/TeamNotes";

describe("Job notes section", () => {
  it("has team notes where Manager notes was, and the bench notes and conclusion unchanged", async () => {
    const onSave = vi.fn(async () => true);
    render(<NotesEditor initTech="Swapped the battery" initConcl="All working" onSave={onSave}
      teamNotes={<div data-testid="team-notes-slot">team notes here</div>} />);
    expect(screen.queryByText(/Manager notes/)).toBeNull();
    expect(screen.queryByText("No manager notes.")).toBeNull();
    expect(screen.getByTestId("team-notes-slot")).toBeInTheDocument();
    expect(screen.getByText("Technician bench notes")).toBeInTheDocument();
    expect(screen.getByLabelText("Technician working notes")).toHaveValue("Swapped the battery");
    expect(screen.getByLabelText("Conclusion the customer sees")).toHaveValue("All working");
    await userEvent.setup().click(screen.getByRole("button", { name: "Save notes" }));
    expect(onSave).toHaveBeenCalledWith("Swapped the battery", "All working");   // writes bench + conclusion only
  });

  it("labels a note copied from the old manager notes", () => {
    render(<TeamNoteEntry note={{ id: "mgrnote-o1", body: "Board-level repair", author: "Moved from manager notes" }} />);
    expect(screen.getByTestId("team-note")).toHaveTextContent("Team note · Moved from manager notes");
  });
});
