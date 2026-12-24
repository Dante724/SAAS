// A role without "Edit work orders" reads the job card's own fields as text, not greyed inputs.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import JobCardFields from "./JobCardFields";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(String(url).includes("/forms/layout")
    ? { items: [
        { ref: "cf:f1", kind: "custom", key: "passcode", label: "Passcode", visible: true, field: { field_key: "passcode", field_label: "Passcode", field_type: "text" } },
        { ref: "cf:f2", kind: "custom", key: "charger", label: "Charger left", visible: true, field: { field_key: "charger", field_label: "Charger left", field_type: "bool" } },
        { ref: "cf:f3", kind: "custom", key: "case", label: "Case", visible: true, field: { field_key: "case", field_label: "Case", field_type: "text" } },
      ] }
    : { items: [] })));
});
afterEach(() => vi.unstubAllGlobals());

describe("JobCardFields read-only", () => {
  it("shows each value as text, with no inputs and no Save", async () => {
    render(<JobCardFields orderId="o1" typeId="t1" value={{ passcode: "1234", charger: true }} onSaved={() => {}} onFlash={() => {}} readOnly />);
    expect(await screen.findByText("1234")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });
});
