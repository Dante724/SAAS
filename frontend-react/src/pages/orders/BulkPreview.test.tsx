import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import BulkPreview from "./BulkPreview";

const PREVIEW = {
  will_change: 2, total: 3, skipped: [{ id: "o3", reason: "Already Ready" }],
  skipped_by_reason: [{ reason: "Already Ready", count: 1 }], summary: "2 will change, 1 skipped (Already Ready)",
  messages: { customers: 2, by_channel: { sms: 2 }, text: "This will text 2 customers" },
  undoable: true, needs_confirm_count: false,
};
type Call = { url: string; body: any; headers: any };
function stub(preview: any, calls: Call[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null, headers: init?.headers });
    const data = url.endsWith("/preview") ? preview : { ok: true, updated: 2, skipped: [], run_id: "r1", undoable: true };
    return { ok: true, status: 200, headers: new Headers(), json: async () => data, text: async () => JSON.stringify(data) } as any;
  }));
}
afterEach(() => vi.unstubAllGlobals());

describe("BulkPreview", () => {
  it("shows the dry run and what it sets off, and runs once without messaging when asked", async () => {
    const calls: Call[] = [];
    stub(PREVIEW, calls);
    const done = vi.fn();
    const u = userEvent.setup();
    render(<BulkPreview ids={["o1", "o2", "o3"]} req={{ action: "set_status", value: "ready", title: "Set status to Ready" }}
      labelOf={(id) => `WO-${id}`} onClose={() => {}} onDone={done} />);
    expect(await screen.findByText(/2 will change/)).toBeTruthy();
    expect(screen.getByText("This will text 2 customers")).toBeTruthy();
    expect(screen.getByText("You can undo this for 24 hours.")).toBeTruthy();
    await u.click(screen.getByRole("button", { name: /Show the 1 skipped one/ }));
    expect(screen.getByText("WO-o3 · Already Ready")).toBeTruthy();
    await u.click(screen.getByLabelText("Change without messaging customers"));
    await u.click(screen.getByRole("button", { name: "Change 2 work orders" }));
    const run = calls.find((c) => c.url.endsWith("/orders/bulk"))!;
    expect(run.body).toMatchObject({ order_ids: ["o1", "o2", "o3"], action: "set_status", value: "ready", silent: true });
    expect(run.headers["Idempotency-Key"]).toBeTruthy();
    expect(done).toHaveBeenCalledWith(expect.objectContaining({ run_id: "r1" }));
  });

  it("asks for the count to be typed before archiving many", async () => {
    const calls: Call[] = [];
    stub({ ...PREVIEW, will_change: 3, skipped: [], skipped_by_reason: [], messages: { customers: 0, by_channel: {}, text: "" }, needs_confirm_count: true }, calls);
    const u = userEvent.setup();
    render(<BulkPreview ids={["a", "b", "c"]} req={{ action: "archive", title: "Archive 3 work orders" }} onClose={() => {}} onDone={() => {}} />);
    const btn = await screen.findByRole("button", { name: "Archive 3 work orders" });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText(/This will/)).toBeNull();
    await u.type(screen.getByLabelText("Type 3 to confirm"), "3");
    expect((btn as HTMLButtonElement).disabled).toBe(false);
    await u.click(btn);
    expect(calls.find((c) => c.url.endsWith("/orders/bulk"))!.body).toMatchObject({ action: "archive", confirm_count: 3 });
  });

  it("says when a change can't be undone and greys out the run when nothing would change", async () => {
    stub({ ...PREVIEW, will_change: 0, undoable: false, messages: { customers: 0, by_channel: {}, text: "" } }, []);
    render(<BulkPreview ids={["o1"]} req={{ action: "create_invoice", title: "Invoice" }} onClose={() => {}} onDone={() => {}} />);
    expect(await screen.findByText(/can't be undone/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Change 0 work orders" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Nothing to change/)).toBeTruthy();
  });

  it("says how much an archive refunds and that undo won't give it back", async () => {
    stub({ ...PREVIEW, will_change: 2, skipped: [], skipped_by_reason: [], undoable: false,
      messages: { customers: 0, by_channel: {}, text: "" },
      refund: { amount: 40, jobs: 1, text: "This will refund £40.00 on 1 job. Undo won't reverse refunds" } }, []);
    render(<BulkPreview ids={["a", "b"]} req={{ action: "archive", title: "Archive 2 work orders" }} onClose={() => {}} onDone={() => {}} />);
    expect(await screen.findByText("This will refund £40.00 on 1 job. Undo won't reverse refunds")).toBeTruthy();
    expect(screen.getByText(/can't be undone, because it gives money back/)).toBeTruthy();
  });
});
