// The server checks the Go payment PIN too (security fix wave PR B): a refusal with
// code pin_required opens the PIN sheet once and retries.
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import { isPinRequired, withServerPin } from "./pin";

const pinErr = () => new ApiError(403, JSON.stringify({ detail: { code: "pin_required", message: "Enter your PIN to take this payment." } }));

describe("server PIN", () => {
  it("spots the server's pin_required refusal only", () => {
    expect(isPinRequired(pinErr())).toBe(true);
    expect(pinErr().message).toBe("Enter your PIN to take this payment.");
    expect(isPinRequired(new ApiError(403, JSON.stringify({ detail: "Your role can't take payments." })))).toBe(false);
    expect(isPinRequired(new ApiError(500, "boom"))).toBe(false);
  });

  it("asks for the PIN once and retries", async () => {
    const run = vi.fn().mockRejectedValueOnce(pinErr()).mockResolvedValueOnce("paid");
    const ask = vi.fn().mockResolvedValue(true);
    await expect(withServerPin(run, ask)).resolves.toBe("paid");
    expect(ask).toHaveBeenCalledTimes(1);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("stops when the person backs out of the PIN", async () => {
    const run = vi.fn().mockRejectedValue(pinErr());
    await expect(withServerPin(run, async () => false)).rejects.toThrow("Enter your PIN");
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("doesn't ask for other errors", async () => {
    const ask = vi.fn();
    await expect(withServerPin(() => Promise.reject(new ApiError(409, "nope")), ask)).rejects.toThrow("nope");
    expect(ask).not.toHaveBeenCalled();
  });
});
