import { describe, it, expect } from "vitest";
import { MAX_FILES, countText, isImage } from "./attachments";
import { canSaveReceipt, receiptBody } from "../go/components/ReceiptSheet";
import { revenueMarks } from "../pages/finance/FinanceHub";

describe("attachments (P2-09/P2-10)", () => {
  it("counts against the server's limit of 10", () => {
    expect(MAX_FILES).toBe(10);
    expect(countText(3)).toBe("3 of 10 files");
  });
  it("tells photos from other files", () => {
    expect(isImage({ mime: "image/jpeg" })).toBe(true);
    expect(isImage({ mime: "application/pdf" })).toBe(false);
  });
  it("Go receipt sends the expense and its photo in one body, never a blob id", () => {
    const b = receiptBody("12.50", "  Screws ", "data:image/jpeg;base64,AAA");
    expect(b).toEqual({ description: "Screws", amount: 12.5, receipt: { data: "data:image/jpeg;base64,AAA", name: "receipt.jpg", mime: "image/jpeg" } });
    expect(JSON.stringify(b)).not.toContain("blob_id");
    expect(receiptBody("3", "", "x").description).toBe("Receipt");
  });
  it("Go receipt needs a photo and an amount", () => {
    expect(canSaveReceipt("12", null)).toBe(false);
    expect(canSaveReceipt("0", "x")).toBe(false);
    expect(canSaveReceipt("4.2", "x")).toBe(true);
  });
  it("the P&L marks revenue only with its own notes", () => {
    expect(revenueMarks({ footnotes: [{ marker: "†", applies_to: "revenue", text: "x" }, { marker: "*", applies_to: "opex", text: "y" }] }).map((f) => f.marker)).toEqual(["†"]);
    expect(revenueMarks(null)).toEqual([]);
  });
});
