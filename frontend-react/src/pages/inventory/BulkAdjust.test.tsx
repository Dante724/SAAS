// QA 391 for the bulk quantity-adjust drawer:
//  #2 a typed number must NOT follow the person to another location — a location change clears them.
//  #3 while the on-hand is loading (or after it fails) the drawer shows "—", disables the boxes and
//     Apply, and never a real-looking 0; a failure offers Try again and refetches.
//  #4 an empty box means "leave this product alone" (it is not sent); a typed 0 is a real zero.
import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/ScanStockPanel", () => ({ default: () => null }));
// cameraScan pulls the optional @zxing camera libs; the drawer under test never scans, so stub it
// out to keep the module graph resolvable without those deps installed.
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));

// A queue of deferred stock-at promises so a test controls when each resolves or fails.
type Deferred = { resolve: (v: any) => void; reject: (e: any) => void };
let pending: Deferred[] = [];
const nextStockAt = () => new Promise((resolve, reject) => { pending.push({ resolve, reject }); });

const api = {
  get: vi.fn((path: string) => {
    if (path.startsWith("/staff/locations")) return Promise.resolve({ items: [{ id: "L1", name: "Main" }, { id: "L2", name: "Andheri" }] });
    if (path.includes("/inventory/stock-at")) return nextStockAt();
    return Promise.resolve({});
  }),
  postOnce: vi.fn(() => Promise.resolve({ ok: true, adjusted: 1 })),
  post: vi.fn(() => Promise.resolve({})),
};
vi.mock("../../api/client", () => ({
  api,
  idempotencyKey: () => "web-test-key",
  downloadAuthed: vi.fn(),
  getLocationScope: () => null,
  openAuthedDoc: vi.fn(),
}));

const ITEMS = [{ id: "p1", name: "Screen" }, { id: "p2", name: "Battery" }] as any;

async function open() {
  const { render, screen, fireEvent, waitFor, act } = await import("@testing-library/react");
  const { BulkAdjustModal } = await import("./InventoryHub");
  const onDone = vi.fn();
  const utils = render(<BulkAdjustModal items={ITEMS} onClose={() => {}} onDone={onDone} />);
  // settle the locations fetch, which selects L1 and kicks off the first stock-at read
  await waitFor(() => expect(pending.length).toBe(1));
  return { ...utils, screen, fireEvent, waitFor, act, onDone };
}

const settle = async (act: any, d: Deferred, levels: Record<string, number>) => { await act(async () => { d.resolve({ levels }); }); };

beforeEach(() => { pending = []; api.get.mockClear(); api.postOnce.mockClear(); });

describe("BulkAdjustModal", () => {
  it("#3 shows — and disables the boxes and Apply while the on-hand loads, then fills in", async () => {
    const { screen, act } = await open();
    // still loading: On hand reads "—", the number boxes are disabled, Apply is disabled
    expect(screen.getAllByText("—").length).toBe(2);
    const boxes = screen.getAllByRole("spinbutton") as HTMLInputElement[];
    expect(boxes.every((b) => b.disabled)).toBe(true);
    expect((screen.getByRole("button", { name: /apply adjustments/i }) as HTMLButtonElement).disabled).toBe(true);
    await settle(act, pending[0], { p1: 5, p2: 2 });
    expect(screen.queryByText("—")).toBeNull();
    expect((screen.getByRole("button", { name: /apply adjustments/i }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("#3 a failed load shows an error with Try again, never a 0, and retry refetches", async () => {
    const { screen, act, fireEvent, waitFor } = await open();
    await act(async () => { pending[0].reject(new Error("boom")); });
    expect(screen.getByText(/couldn't load the on-hand/i)).toBeTruthy();
    expect(screen.getAllByText("—").length).toBe(2);         // not a real-looking 0
    expect((screen.getByRole("button", { name: /apply adjustments/i }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() => expect(pending.length).toBe(2));       // it refetched
    await settle(act, pending[1], { p1: 3, p2: 1 });
    expect(screen.queryByText(/couldn't load/i)).toBeNull();
  });

  it("#2 a typed quantity does not follow to another location", async () => {
    const { screen, act, fireEvent, waitFor } = await open();
    await settle(act, pending[0], { p1: 5, p2: 2 });
    const box = () => screen.getAllByRole("spinbutton")[0] as HTMLInputElement;
    fireEvent.change(box(), { target: { value: "9" } });      // type 9 for p1 at Main
    expect(box().value).toBe("9");
    // switch to Andheri → the typed 9 is cleared, boxes disabled while the new on-hand loads
    fireEvent.change(screen.getByDisplayValue("Main"), { target: { value: "L2" } });
    await waitFor(() => expect(pending.length).toBe(2));
    await settle(act, pending[1], { p1: 4, p2: 0 });
    expect(box().value).toBe("4");                            // Andheri's on-hand, not the 9 from Main
  });

  it("#2 asks only for the locations this person can reach", async () => {
    await open();
    expect(api.get.mock.calls.some((c) => String(c[0]).includes("/staff/locations") && String(c[0]).includes("reachable=1"))).toBe(true);
  });

  it("#3 'Set to' a negative number is refused with a clear message, nothing sent", async () => {
    const { screen, act, fireEvent } = await open();
    await settle(act, pending[0], { p1: 5, p2: 2 });          // mode defaults to "Set to"
    fireEvent.change(screen.getAllByRole("spinbutton")[0], { target: { value: "-3" } });
    fireEvent.click(screen.getByRole("button", { name: /apply adjustments/i }));
    expect(screen.getByText(/can't be below 0/i)).toBeTruthy();
    expect(api.postOnce).not.toHaveBeenCalled();
  });

  it("#4 a lost reply keeps what was typed, warns to check, and reloads On hand", async () => {
    const { screen, act, fireEvent, waitFor } = await open();
    await settle(act, pending[0], { p1: 5, p2: 2 });
    fireEvent.change(screen.getAllByRole("spinbutton")[0], { target: { value: "9" } });
    api.postOnce.mockImplementationOnce(() => Promise.reject(new Error("Idempotency-Key was used with a different request")));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /apply adjustments/i })); });
    await waitFor(() => expect(screen.getByText(/may already have gone through/i)).toBeTruthy());
    expect((screen.getAllByRole("spinbutton")[0] as HTMLInputElement).value).toBe("9");   // kept
    await waitFor(() => expect(pending.length).toBe(2));        // On hand refetched to the server truth
  });

  it("#4 an empty box is left out; a typed 0 is sent as a real zero", async () => {
    const { screen, act, fireEvent, waitFor } = await open();
    await settle(act, pending[0], { p1: 5, p2: 2 });
    const boxes = () => screen.getAllByRole("spinbutton") as HTMLInputElement[];
    fireEvent.change(boxes()[0], { target: { value: "" } });   // p1 cleared → leave alone
    fireEvent.change(boxes()[1], { target: { value: "0" } });  // p2 set to a real 0
    fireEvent.click(screen.getByRole("button", { name: /apply adjustments/i }));
    await waitFor(() => expect(api.postOnce).toHaveBeenCalled());
    const body = api.postOnce.mock.calls[0][1] as any;
    expect(body.rows).toEqual([{ part_id: "p2", set_qty: 0, note: null }]);
  });
});
