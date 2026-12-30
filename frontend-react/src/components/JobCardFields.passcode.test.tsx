// A passcode field on the open job: the code is on the item, so the field shows the item's locked box,
// says when it is needed to close, and rules that depend on it see it as filled in.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
import JobCardFields from "./JobCardFields";
import { DevicePasscode } from "../pages/orders/WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const code = { id: "f1", field_key: "passcode", field_label: "Passcode", field_type: "text", locked_code: true };
const tested = { id: "f2", field_key: "tested", field_label: "Unlock tested", field_type: "text", show_when_field_key: "passcode", show_when_op: "filled" };
let puts: any[];
beforeEach(() => {
  puts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT") { puts.push([url, JSON.parse(String(init.body))]); return reply({ ok: true, has_passcode: true }); }
    if (url.includes("/passcode")) return reply({ passcode: "4821", earlier: [{ code: "old-2", label: "Passcode", job: "WO-7" }] });
    if (url.includes("/forms/layout")) return reply({ items: [
      { ref: "cf:f1", kind: "custom", key: "passcode", label: "Passcode", visible: true, require: "close", field: code },
      { ref: "cf:f2", kind: "custom", key: "tested", label: "Unlock tested", visible: true, require: "", field: tested }] });
    return reply({ items: [code, tested] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const show = (has: boolean, extra: object = {}) => {
  const onChanged = vi.fn();
  render(<JobCardFields orderId="o1" typeId="t1" value={{}} onSaved={() => {}} onFlash={() => {}} hasCode={has}
    passcode={<DevicePasscode bare assetId="d1" hasPasscode={has} onFlash={() => {}} onChanged={onChanged} />} {...extra} />);
  return { u: userEvent.setup(), onChanged };
};

describe("a passcode needed to close", () => {
  it("can be added on the open job, onto the item", async () => {
    const { u, onChanged } = show(false);
    expect(await screen.findByRole("group", { name: "Passcode" })).toHaveTextContent("Needed to close");
    expect(screen.queryByLabelText("Unlock tested")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Add device passcode" }));
    await u.type(screen.getByLabelText("Device passcode"), "4821{Enter}");
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(true));
    expect(puts).toEqual([["/api/assets/d1/passcode", { passcode: "4821" }]]);
  });

  it("is settled by the code on the item, which also shows the questions that depend on it", async () => {
    const { u } = show(true);
    expect(await screen.findByLabelText("Unlock tested")).toBeInTheDocument();
    expect(screen.queryByText("Needed to close")).toBeNull();
    expect(screen.queryByText("4821")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Show" }));
    expect(await screen.findByText("4821")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Earlier passcodes" })).toHaveTextContent("Earlier, WO-7: old-2");
    await u.click(screen.getByRole("button", { name: "Hide" }));
    expect(screen.queryByText("old-2")).toBeNull();
  });

  it("says so when the saved code can't be read", async () => {
    const usual = fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => url.includes("/passcode") && init?.method !== "PUT" ? reply({ passcode: null, unreadable: true, earlier: [] }) : usual(url, init)));
    const { u } = show(true);
    await u.click(await screen.findByRole("button", { name: "Show" }));
    expect(await screen.findByText(/is saved but can't be read right now/)).toBeInTheDocument();
    expect(screen.queryByText("(empty)")).toBeNull();
  });

  it("a view-only role sees that there is one, never what it is", async () => {
    show(true, { readOnly: true, value: { passcode: "9999" } });
    expect(await screen.findByText("Locked on the item")).toBeInTheDocument();
    expect(screen.queryByText("9999")).toBeNull();
  });

  it("a job with no item keeps its own box", async () => {
    show(false, { passcode: undefined });
    expect(await screen.findByLabelText(/^Passcode/)).toBeInTheDocument();
  });
});
