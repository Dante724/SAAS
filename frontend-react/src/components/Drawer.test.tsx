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
