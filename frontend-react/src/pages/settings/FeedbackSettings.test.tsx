// QA 12-13 bug 19: feedback requests go out when a job reaches the chosen status, but the editor
// had no status picker and always saved none, so no request was ever created.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: null, can: () => true, loading: false }) }));
const put = vi.fn(async () => ({}));
let settings: any = null;
vi.mock("../../api/client", () => ({
  api: {
    get: vi.fn(async (url: string) => url.startsWith("/statuses")
      ? { items: [
        { id: "s-new", key: "new", name: "New", status_group: "new", is_terminal: false },
        { id: "s-done", key: "done", name: "Done", status_group: "closed_success", is_terminal: true },
      ] }
      : { settings }),
    put: (...a: unknown[]) => (put as any)(...a),
  },
}));

import { FeedbackSettingsEditor } from "./SettingsHub";

beforeEach(() => { put.mockClear(); settings = null; });

describe("Customer feedback: which status sends the request", () => {
  it("saves the picked status", async () => {
    const u = userEvent.setup();
    render(<FeedbackSettingsEditor />);
    await u.click(await screen.findByRole("switch", { name: /ask customers for feedback/i }));
    const pick = await screen.findByLabelText("Send it when the job reaches");
    await u.selectOptions(pick, "s-done");
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(put).toHaveBeenCalledWith("/feedback/settings", expect.objectContaining({ active: true, trigger_status_id: "s-done" }));
  });

  it("won't switch requests on with no status, and says why", async () => {
    const u = userEvent.setup();
    render(<FeedbackSettingsEditor />);
    await u.click(await screen.findByRole("switch", { name: /ask customers for feedback/i }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(put).not.toHaveBeenCalled();
    expect(await screen.findByRole("status")).toHaveTextContent("Pick the status that sends the request");
  });

  it("warns when requests are on but no status was ever picked", async () => {
    settings = { system: "five_point", active: true, trigger_status_id: null };
    render(<FeedbackSettingsEditor />);
    expect(await screen.findByText(/no request is sent until you pick a status/i)).toBeInTheDocument();
  });
});
