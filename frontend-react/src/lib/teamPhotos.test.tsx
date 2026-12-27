import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { Avatar } from "../pages/orders/look";
import { resetTeamPhotos } from "./teamPhotos";

const PIC = "data:image/jpeg;base64,AAAA";
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  resetTeamPhotos();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.includes("/staff/photos") ? reply({ e1: PIC }) : reply({}))));
});
afterEach(() => vi.unstubAllGlobals());

describe("person circles show the employee's photo, like Orderry", () => {
  it("shows the photo for an employee who set one", async () => {
    const { container } = render(<Avatar name="Priya Patel" personId="e1" />);
    await vi.waitFor(() => expect(container.querySelector("img")?.getAttribute("src")).toBe(PIC));
    expect(screen.queryByText("PP")).toBeNull();
  });

  it("keeps initials for someone without a photo, and for customers (no id)", async () => {
    render(<><Avatar name="Amit Singh" personId="e2" /><Avatar name="Neha Gupta" /></>);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.getByText("AS")).toBeTruthy();
    expect(screen.getByText("NG")).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
  });
});
