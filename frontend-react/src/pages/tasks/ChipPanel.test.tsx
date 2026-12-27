// Quick add's small panels ("Others", "Pick date") close on a click outside the chip group. A
// TeklySelect inside draws its list on <body>, so a mouse pick there must count as inside: before
// the fix the panel closed on mousedown and the person was never chosen.
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef, useState } from "react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import { ChipPanel } from "./MyDay";
import TeklySelect from "../../components/TeklySelect";

function Harness({ onPick }: { onPick: (v: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(true);
  const [v, setV] = useState("");
  return (
    <div>
      <div ref={box}>
        <ChipPanel open={open} box={box} label="Choose a person" onClose={() => setOpen(false)}>
          {/* forcePanel: the real Tekly list on <body>, as users see it (tests default to native). */}
          <TeklySelect forcePanel value={v} aria-label="Who it's for" onChange={(e) => { setV(e.target.value); onPick(e.target.value); }}>
            <option value="">Choose a person…</option>
            <option value="e2">Jane Kim</option>
          </TeklySelect>
        </ChipPanel>
      </div>
      <button type="button">Elsewhere</button>
    </div>
  );
}

describe("ChipPanel", () => {
  it("a mouse pick in a TeklySelect's list (drawn on <body>) lands; the panel stays open for it", async () => {
    const u = userEvent.setup();
    const onPick = vi.fn();
    render(<Harness onPick={onPick} />);
    await u.click(screen.getByRole("combobox", { name: "Who it's for" }));
    await u.click(await screen.findByRole("option", { name: "Jane Kim" }));
    expect(onPick).toHaveBeenCalledWith("e2");
    expect(screen.getByRole("dialog", { name: "Choose a person" })).toBeInTheDocument();
  });

  it("still closes on a click outside", async () => {
    const u = userEvent.setup();
    render(<Harness onPick={() => {}} />);
    await u.click(screen.getByRole("button", { name: "Elsewhere" }));
    expect(screen.queryByRole("dialog", { name: "Choose a person" })).toBeNull();
  });
});
