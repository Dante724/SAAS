import { describe, expect, it } from "vitest";
import { parseMoneyInput } from "./moneyInput";

describe("parseMoneyInput", () => {
  it("reads plain amounts", () => {
    expect(parseMoneyInput("40")).toBe(40);
    expect(parseMoneyInput("12.5")).toBe(12.5);
    expect(parseMoneyInput(" 12.50 ")).toBe(12.5);
    expect(parseMoneyInput(".5")).toBe(0.5);
    expect(parseMoneyInput("0")).toBe(0);
  });

  it("reads a comma between thousands as grouping, not as a decimal mark", () => {
    expect(parseMoneyInput("1,500")).toBe(1500);
    expect(parseMoneyInput("12,345,678")).toBe(12345678);
    expect(parseMoneyInput("1,500.25")).toBe(1500.25);
    expect(parseMoneyInput("1.500,25")).toBe(1500.25);
    expect(parseMoneyInput("1.500.000")).toBe(1500000);
  });

  it("reads a comma with one or two digits after it as the decimal mark", () => {
    expect(parseMoneyInput("12,50")).toBe(12.5);
    expect(parseMoneyInput("12,5")).toBe(12.5);
    expect(parseMoneyInput("0,99")).toBe(0.99);
    expect(parseMoneyInput(",5")).toBe(0.5);
  });

  it("reads Indian digit grouping", () => {
    expect(parseMoneyInput("1,50,000")).toBe(150000);
    expect(parseMoneyInput("12,34,567.50")).toBe(1234567.5);
    expect(parseMoneyInput("₹ 1,00,00,000")).toBe(10000000);
  });

  it("reads a trailing decimal mark as no cents", () => {
    expect(parseMoneyInput("12.")).toBe(12);
    expect(parseMoneyInput("1,500.")).toBe(1500);
    expect(parseMoneyInput("5,")).toBe(5);
  });

  it("tolerates a currency sign and spaces between groups", () => {
    expect(parseMoneyInput("$1,500")).toBe(1500);
    expect(parseMoneyInput("€ 12,50")).toBe(12.5);
    expect(parseMoneyInput("1 500")).toBe(1500);
  });

  it("refuses anything it can't read exactly, rather than guessing", () => {
    for (const s of ["", "  ", "abc", "1,5000", "12,345,6", "1.2.3", "1,234,56", "1.500.25", "12..5", "1,,5", "-5", "1e3", "12,50.00", "1,50,00", "12,3,456", "123,45,678", ".", ",", "1.500,250", "1 50"]) {
      expect(parseMoneyInput(s), s).toBeNull();
    }
  });

  it("never reads more than two decimal places as money", () => {
    expect(parseMoneyInput("1.505")).toBeNull();
    expect(parseMoneyInput("1.50")).toBe(1.5);
  });
});
