import { describe, it, expect } from "vitest";
import { runNote, type Run } from "./ActivityLogPage";

const base: Run = { id: "r", title: "Changed status to Ready on 2 work orders", action: "set_status", count: 2, skipped_count: 0,
  silent: false, created_at: "2026-12-11T09:00:00", undoable: true, undo_until: "2026-12-12T09:00:00", can_undo: true,
  undo_blocked_reason: null, undone_at: null };

describe("runNote", () => {
  it("says until when undo is possible, who undid it, or why not", () => {
    expect(runNote(base)).toMatch(/^Undo possible until /);
    expect(runNote({ ...base, can_undo: false, undone_at: "2026-12-11T10:00:00", undone_by_name: "Anna",
      undo_result: { restored: 1, skipped: [], message: "Restored 1 work order" } })).toBe("Undone by Anna: Restored 1 work order");
    expect(runNote({ ...base, can_undo: false, undo_blocked_reason: "Undo is only possible for 24 hours after the change" }))
      .toBe("Undo is only possible for 24 hours after the change");
  });
});
