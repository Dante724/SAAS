import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import ProfitLine, { profitSentence } from "./ProfitLine";

describe("profit line (P2-13)", () => {
  it("reads as one sentence from the server's figures", () => {
    expect(profitSentence({ price: 180, parts: 62, labour: 35, commission: 0, profit: 83, lost_money: false }, "£"))
      .toBe("Price £180 − parts £62 − labour £35 = £83 profit");
  });
  it("adds commission only when there is some, and says loss", () => {
    const s = profitSentence({ price: "50.00", parts: "40.00", labour: "35.00", commission: "5.00", profit: "-30.00", lost_money: true }, "£");
    expect(s).toBe("Price £50 − parts £40 − labour £35 − commission £5 = £30 loss");
  });
  it("shows pence on every figure once any has them (review 5)", () => {
    expect(profitSentence({ price: "180.00", parts: "62.50", labour: "35.00", commission: "0.00", profit: "82.50", lost_money: false }, "£"))
      .toBe("Price £180.00 − parts £62.50 − labour £35.00 = £82.50 profit");
  });
  it("marks a job that lost money", () => {
    render(<ProfitLine data={{ price: 0, parts: 0, labour: 10, commission: 0, profit: -10, lost_money: true }} />);
    expect(screen.getByTestId("profit-line")).toHaveTextContent("This job lost money");
  });
});
