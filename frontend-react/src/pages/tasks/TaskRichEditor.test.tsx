// The task description editor: what was there stays, only real changes are saved, nothing typed is lost.
import { describe, it, expect, vi, beforeAll } from "vitest";
import { act, render, screen } from "@testing-library/react";
import TaskRichEditor from "./TaskRichEditor";
import { plainToHtml } from "./plainToHtml";

beforeAll(() => {   // jsdom has no layout
  document.elementFromPoint = () => null;
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
  Range.prototype.getBoundingClientRect = () => ({ top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }) as DOMRect;
});

const box = () => screen.findByRole("textbox", { name: "Description" });
const editorOf = (el: HTMLElement) => (el as any).editor;

describe("TaskRichEditor", () => {
  it("turns plain words into safe markup, a line each", () => {
    expect(plainToHtml("Ask <Ann>\nR&D")).toBe("<p>Ask &lt;Ann&gt;</p><p>R&amp;D</p>");
  });

  it("saves nothing when nothing changed", async () => {
    const onSave = vi.fn();
    const { unmount } = render(<TaskRichEditor html={plainToHtml("Old note")} onSave={onSave} />);
    const el = await box();
    expect(el).toHaveTextContent("Old note");
    act(() => { editorOf(el).commands.focus(); editorOf(el).commands.blur(); });
    unmount();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("saves what was typed when the task is closed with the cursor still in the box", async () => {
    const onSave = vi.fn();
    const { unmount } = render(<TaskRichEditor html={plainToHtml("Old note")} onSave={onSave} />);
    const el = await box();
    act(() => { editorOf(el).commands.setContent("<p>Ask for</p><p><strong>OEM</strong></p>"); });
    unmount();
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave).toHaveBeenCalledWith("<p>Ask for</p><p><strong>OEM</strong></p>", "Ask for\nOEM");
  });

  it("a newer text from the server doesn't replace unsaved typing", async () => {
    const onSave = vi.fn();
    const { rerender } = render(<TaskRichEditor html="<p>One</p>" onSave={onSave} />);
    const el = await box();
    rerender(<TaskRichEditor html="<p>Two</p>" onSave={onSave} />);
    expect(el).toHaveTextContent("Two");
    act(() => { editorOf(el).commands.setContent("<p>Mine</p>"); });
    rerender(<TaskRichEditor html="<p>Three</p>" onSave={onSave} />);
    expect(el).toHaveTextContent("Mine");
  });
});
