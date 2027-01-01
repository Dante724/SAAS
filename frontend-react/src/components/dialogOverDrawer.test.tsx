// One press of Escape closes one thing: the window on top, not the panel under it as well.
import { useCallback, useState } from "react";
import { expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import Drawer from "./Drawer";
import Dialog from "./Dialog";

function Labels() {
  const [open, setOpen] = useState(true);
  const close = useCallback(() => act(() => setOpen(false)), []);      // gone at once, as in a browser
  return open ? <Dialog title="Labels" onClose={close}>x</Dialog> : null;
}
const labels = <Labels />;

it("Escape closes the dialog and leaves the drawer open, even when the drawer listens last", () => {
  const closed = vi.fn();
  const page = () => <Drawer label="Job" onClose={() => closed()}>{labels}</Drawer>;
  const { rerender } = render(page());
  rerender(page());      // a new onClose: the drawer's listener is now the last one
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  expect(screen.queryByRole("dialog", { name: "Labels" })).toBeNull();
  expect(closed).not.toHaveBeenCalled();
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  expect(closed).toHaveBeenCalledTimes(1);
});
