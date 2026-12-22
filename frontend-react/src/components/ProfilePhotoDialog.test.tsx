import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { resetTeamPhotos } from "../lib/teamPhotos";

vi.mock("../go/lib/photos", () => ({ shrinkPhoto: vi.fn(async () => "data:image/jpeg;base64,SMALL") }));
import ProfilePhotoDialog from "./ProfilePhotoDialog";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: [string, string, any][] = [];
beforeEach(() => {
  resetTeamPhotos(); calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push([init?.method || "GET", url, init?.body ? JSON.parse(String(init.body)) : null]);
    return url.includes("/staff/photos") ? reply({}) : init?.method === "DELETE" ? reply(null, 204) : reply({ ok: true });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Your photo", () => {
  it("uploads a shrunk photo, main action first", async () => {
    const onChanged = vi.fn();
    render(<ProfilePhotoDialog me={{ id: "e1", name: "Priya Patel", has_photo: false }} onClose={() => {}} onChanged={onChanged} />);
    const buttons = screen.getAllByRole("button").map((b) => b.textContent);
    expect(buttons.indexOf("Upload photo")).toBeLessThan(buttons.indexOf("Close"));
    expect(screen.queryByText("Remove photo")).toBeNull();
    fireEvent.change(screen.getByLabelText("Choose a photo"), { target: { files: [new File(["x"], "me.png", { type: "image/png" })] } });
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled());
    const put = calls.find(([m, u]) => m === "PUT" && u.includes("/auth/me/photo"));
    expect(put?.[2]).toEqual({ data: "data:image/jpeg;base64,SMALL" });
  });

  it("removes the photo", async () => {
    const onChanged = vi.fn();
    render(<ProfilePhotoDialog me={{ id: "e1", name: "Priya Patel", has_photo: true }} onClose={() => {}} onChanged={onChanged} />);
    expect(screen.getByText("Change photo")).toBeTruthy();
    await userEvent.click(screen.getByText("Remove photo"));
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(calls.some(([m, u]) => m === "DELETE" && u.includes("/auth/me/photo"))).toBe(true);
  });
});
