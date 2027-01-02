// The side panel keeps the keyboard inside it and hands it back when it closes.
import { useState } from "react";
import { it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Drawer from "./Drawer";

function Page() {
  const [open, setOpen] = useState(false);
  return <><button onClick={() => setOpen(true)}>Open it</button>
    {open && <Drawer label="Panel" title="Panel" onClose={() => setOpen(false)} footer={<button>Save</button>}><input aria-label="Name" autoFocus /></Drawer>}</>;
}

it("Tab goes round inside, and closing returns to the button that opened it", async () => {
  vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue([{}] as unknown as DOMRectList);   // jsdom has no layout
  const u = userEvent.setup();
  render(<Page />);
  await u.click(screen.getByRole("button", { name: "Open it" }));
  expect(screen.getByLabelText("Name")).toHaveFocus();
  await u.tab(); expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
  await u.tab(); expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
  await u.tab({ shift: true }); expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
  await u.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: "Open it" })).toHaveFocus();
  vi.restoreAllMocks();
});

function Plain() {
  const [open, setOpen] = useState(false);
  return <><button onClick={() => setOpen(true)}>Open it</button><a href="#behind">Behind</a>
    {open && <Drawer label="Panel" title="Panel" onClose={() => setOpen(false)} footer={<button>Save</button>}><p>Nothing to type here</p></Drawer>}</>;
}

it("a panel with no field of its own takes the keyboard when it opens: Tab and Shift+Tab stay inside, Escape hands it back", async () => {
  vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue([{}] as unknown as DOMRectList);
  const u = userEvent.setup();
  render(<Plain />);
  await u.click(screen.getByRole("button", { name: "Open it" }));
  const panel = screen.getByRole("dialog");
  expect(panel.contains(document.activeElement)).toBe(true);
  expect(screen.getByRole("button", { name: "Open it" })).not.toHaveFocus();
  await u.tab(); expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
  await u.tab(); expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
  await u.tab(); expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
  await u.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Open it" })).toHaveFocus();
  // Straight after opening, Shift+Tab goes to the last control inside, never to the page behind.
  await u.click(screen.getByRole("button", { name: "Open it" }));
  await u.tab({ shift: true }); expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
  vi.restoreAllMocks();
});
