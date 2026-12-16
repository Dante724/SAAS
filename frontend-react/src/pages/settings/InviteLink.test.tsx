// QA 12-13 bug 20: with no email provider an invite went nowhere and the screen said "Saved".
// When the server says it wasn't emailed, the inviter is offered the link to send themselves.
import { describe, it, expect, vi, beforeEach } from "vitest";

const confirmDialog = vi.fn(async () => true);
const alertDialog = vi.fn(async () => {});
vi.mock("../../lib/dialog", () => ({ confirmDialog: (...a: unknown[]) => (confirmDialog as any)(...a), alertDialog: (...a: unknown[]) => (alertDialog as any)(...a), promptDialog: vi.fn() }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async () => ({})) } }));

import { offerInviteLink } from "./SettingsHub";

const writeText = vi.fn(async (_t: string) => {});
beforeEach(() => {
  confirmDialog.mockClear(); alertDialog.mockClear(); writeText.mockClear();
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});

describe("offerInviteLink", () => {
  it("does nothing when the invite was emailed", async () => {
    expect(await offerInviteLink({ emailed: true }, "a@b.co")).toBe(false);
    expect(confirmDialog).not.toHaveBeenCalled();
  });

  it("offers to copy the link, made absolute, when it wasn't emailed", async () => {
    expect(await offerInviteLink({ emailed: false, invite_url: "/accept-invite?token=abc" }, "a@b.co")).toBe(true);
    expect(confirmDialog).toHaveBeenCalledWith(expect.stringContaining("a@b.co"), expect.objectContaining({ confirmLabel: "Copy invite link" }));
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/accept-invite?token=abc`);
  });

  it("keeps a full link as it is", async () => {
    await offerInviteLink({ emailed: false, invite_url: "https://app.tekly.test/accept-invite?token=x" }, "a@b.co");
    expect(writeText).toHaveBeenCalledWith("https://app.tekly.test/accept-invite?token=x");
  });
});
