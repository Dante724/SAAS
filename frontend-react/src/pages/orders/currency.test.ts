// F12 (W1-09): ₹ showed in the browser for shops that don't use rupees. Two causes: the symbol
// cached in localStorage outlived the shop it came from (signing in to another shop kept it), and
// the cash screen knew only 5 currencies (anything else showed no symbol at all).
import { describe, it, expect, beforeEach } from "vitest";
import { accountSymbol, clearCurrencySymbol, currencySymbol, money, setCurrencySymbol, symbolFor } from "./types";
import { applyMeCurrency } from "../../context/Me";

beforeEach(() => { localStorage.clear(); clearCurrencySymbol(); });

describe("symbolFor", () => {
  it("covers CHF, JPY, BRL and more; an unknown code falls back to the code", () => {
    expect(symbolFor("GBP")).toBe("£");
    expect(symbolFor("JPY")).toBe("¥");
    expect(symbolFor("BRL")).toBe("R$");
    expect(symbolFor("INR")).toBe("₹");
    expect(symbolFor("USD")).toBe("$");
    expect(symbolFor("CHF")).toBe("CHF");
    expect(symbolFor("eur")).toBe("€");
    expect(symbolFor("ZZ")).toBe("ZZ");      // not a currency code at all
    expect(symbolFor("")).toBe("");
    expect(symbolFor(undefined)).toBe("");
  });
});

describe("the cached symbol", () => {
  it("switching shop (sign-out / sign-in) clears the cached symbol", () => {
    setCurrencySymbol("₹");
    expect(localStorage.getItem("ros_cur_sym")).toBe("₹");
    clearCurrencySymbol();
    expect(localStorage.getItem("ros_cur_sym")).toBeNull();
    expect(currencySymbol()).not.toBe("₹");
  });

  it("/me always sets the symbol, even when it sends none (derived from the code)", () => {
    setCurrencySymbol("₹");                                     // left over from another shop
    applyMeCurrency({ currency: "", currency_code: "GBP" });
    expect(currencySymbol()).toBe("£");
    applyMeCurrency({ currency: "kr", currency_code: "SEK" });
    expect(currencySymbol()).toBe("kr");
  });
});

describe("accountSymbol (cash screen)", () => {
  it("shows any account currency, not only 5 hard-coded ones", () => {
    setCurrencySymbol("£");
    expect(accountSymbol("JPY")).toBe("¥");
    expect(accountSymbol("CHF")).toBe("CHF");
    expect(accountSymbol("BRL")).toBe("R$");
    expect(accountSymbol(undefined)).toBe("£");                  // a base-currency account
    expect(accountSymbol(null)).toBe("£");
  });
});

// Mirrors the backend format_money rule: a letter-only symbol longer than one character
// ("CHF", "kr", "AED") reads as a word, so a space separates it from the number.
describe("money spacing", () => {
  it("puts a space after a letter code, none after a sign symbol", () => {
    expect(money(1250, "CHF")).toBe("CHF 1,250");
    expect(money(99, "kr")).toBe("kr 99");
    expect(money(0, "CHF")).toBe("CHF 0");
    expect(money(-135, "AED")).toBe("\u2212AED 135");
    expect(money(1250, "$")).toBe("$1,250");
    expect(money(1250, "€")).toBe("€1,250");
    expect(money(1250, "R$")).toBe("R$1,250");       // not letters only
    expect(money(1250, "\u20b9")).toBe("\u20b91,250");
    expect(money(5, "")).toBe("5");
  });
});
