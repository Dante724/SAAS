import { describe, it, expect, vi } from "vitest";
import { readQtyInput, sanitizeQtyKeystroke, selectOnFocus } from "./numberField";

// r3-qa-01: a money box that shows "0" turned a typed 45 into 450, because clicking in the
// middle of the "0" put the caret before it. Selecting the whole field on focus means the first
// digit replaces the 0 (the behaviour Orderry's number boxes have).
describe("selectOnFocus", () => {
  it("selects the whole field so the first digit replaces a leading 0", () => {
    const select = vi.fn();
    selectOnFocus({ currentTarget: { select } } as any);
    expect(select).toHaveBeenCalledTimes(1);
  });
});

// r3-qa-02: a line quantity typed as "1.5" was saved as 15 because the keystroke filter dropped
// the decimal point, and Done rounded it. The quantity reader keeps the decimal.
describe("sanitizeQtyKeystroke", () => {
  it("keeps digits and a single decimal point (never drops the point)", () => {
    expect(sanitizeQtyKeystroke("1.5")).toBe("1.5");
    expect(sanitizeQtyKeystroke("1.5kg")).toBe("1.5");
    expect(sanitizeQtyKeystroke("0.25")).toBe("0.25");
  });
  it("keeps only the first decimal point", () => {
    expect(sanitizeQtyKeystroke("1.5.2")).toBe("1.52");
  });
  it("strips letters and signs", () => {
    expect(sanitizeQtyKeystroke("-3abc")).toBe("3");
  });
});

describe("readQtyInput", () => {
  it("reads a whole number", () => expect(readQtyInput("3")).toBe(3));
  it("keeps a decimal quantity (1.5 stays 1.5, not 15 and not 2)", () => expect(readQtyInput("1.5")).toBe(1.5));
  it("keeps a quarter", () => expect(readQtyInput("0.25")).toBe(0.25));
  it("is null for empty or unreadable input", () => {
    expect(readQtyInput("")).toBeNull();
    expect(readQtyInput("   ")).toBeNull();
    expect(readQtyInput("abc")).toBeNull();
    expect(readQtyInput(".")).toBeNull();
  });
});
