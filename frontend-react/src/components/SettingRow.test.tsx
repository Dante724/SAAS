// NumField (settings numbers with a unit inside, e.g. the cash tolerance in Sense): a decimal comma
// is a decimal mark, so "12,50" is 12.5 (it used to become 1250).
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import { NumField } from "./SettingRow";

function Harness({ spy, max, start = 0 }: { spy: (v: number) => void; max?: number; start?: number }) {
  const [v, setV] = useState<number>(start);
  return <><label htmlFor="tol">Tolerance</label><NumField id="tol" value={v} onChange={(n) => { setV(n); spy(n); }} unit="€" max={max} /></>;
}

describe("NumField", () => {
  it("'12,50' reports 12.5 and keeps what was typed while typing", async () => {
    const spy = vi.fn();
    render(<Harness spy={spy} />);
    const input = screen.getByLabelText("Tolerance");
    await userEvent.clear(input);
    await userEvent.type(input, "12,50");
    expect(spy).toHaveBeenLastCalledWith(12.5);
    expect(input).toHaveValue("12,50");
  });

  it("thousands with a comma ('1,500') is 1500; the max still applies", async () => {
    const spy = vi.fn();
    render(<Harness spy={spy} max={1000} />);
    const input = screen.getByLabelText("Tolerance");
    await userEvent.clear(input);
    await userEvent.type(input, "1,500");
    expect(spy).toHaveBeenLastCalledWith(1000);
    fireEvent.blur(input);
    expect(input).toHaveValue("1000");
  });

  it("something it can't read is marked invalid and the last good value stands", async () => {
    const spy = vi.fn();
    render(<Harness spy={spy} start={5} />);
    const input = screen.getByLabelText("Tolerance");
    await userEvent.clear(input);
    await userEvent.type(input, "1.2.3");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(spy).not.toHaveBeenCalledWith(123);
    fireEvent.blur(input);
    expect(input).not.toHaveAttribute("aria-invalid");
  });
});
