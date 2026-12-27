// P3-05 — "Your part has arrived": the flag on the work orders list and the offer on the job.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import { PartArrivedBanner, PartArrivedTag, usePartArrival, usePartArrivedFlags, type PartArrival } from "./PartArrived";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: { url: string; method: string }[] = [];
let routes: Record<string, unknown> = {};

beforeEach(() => {
  calls = [];
  routes = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method || "GET" });
    const hit = Object.keys(routes).find((k) => url.includes(k));
    return reply(hit ? routes[hit] : {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const TEXT = "Good news, the part for your Apple iPhone 14 has arrived. We're back on your repair and will let you know when it's ready.";
const ready: PartArrival = {
  alert: { id: "a1", parts: "iPhone 13 screen" },
  offer: { text: TEXT, can_send: true, reason: null },
};

describe("PartArrivedBanner", () => {
  it("shows what arrived and the ready-made text, and sends it only when tapped", async () => {
    routes["/part-arrivals/a1/text"] = { delivery: { status: "sent", message: "Sent by text to the customer." } };
    const onDone = vi.fn(), onFlash = vi.fn();
    const u = userEvent.setup();
    render(<PartArrivedBanner data={ready} onDone={onDone} onFlash={onFlash} />);
    expect(screen.getByText("Part arrived: iPhone 13 screen")).toBeTruthy();
    expect(screen.getByText(TEXT)).toBeTruthy();
    expect(calls).toEqual([]);                                    // nothing goes out on its own
    const send = screen.getByRole("button", { name: /Text the customer/ });
    // the main action comes first, on the left
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Text the customer", "Got it"]);
    await u.click(send);
    expect(calls).toEqual([{ url: "/api/part-arrivals/a1/text", method: "POST" }]);
    await vi.waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(onFlash).toHaveBeenCalledWith("Sent by text to the customer.", undefined);
  });

  it("greys the send button with the reason when the shop has no texts or email", async () => {
    const reason = "Texts and emails aren't set up. Connect one in Settings → Integrations.";
    render(<PartArrivedBanner data={{ ...ready, offer: { text: TEXT, can_send: false, channel: null, reason } }} onDone={() => {}} />);
    const send = screen.getByRole("button", { name: /Send to the customer/ }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    expect(send.title).toBe(reason);
    expect(screen.getByText(reason)).toBeTruthy();                // said in words, not only on hover
    expect((screen.getByRole("button", { name: "Got it" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("says Email when the message will go by email", () => {
    render(<PartArrivedBanner data={{ ...ready, offer: { text: TEXT, can_send: true, channel: "email", reason: null } }} onDone={() => {}} />);
    expect(screen.getByRole("button", { name: /Email the customer/ })).toBeTruthy();
  });

  it("Got it clears the alert", async () => {
    const onDone = vi.fn();
    const u = userEvent.setup();
    render(<PartArrivedBanner data={ready} onDone={onDone} />);
    await u.click(screen.getByRole("button", { name: "Got it" }));
    expect(calls).toEqual([{ url: "/api/part-arrivals/a1/dismiss", method: "POST" }]);
    await vi.waitFor(() => expect(onDone).toHaveBeenCalled());
  });

  it("shows nothing when the job has no alert", () => {
    const { container } = render(<PartArrivedBanner data={{ alert: null }} onDone={() => {}} />);
    expect(container.textContent).toBe("");
  });
});

function Hooked({ orderId }: { orderId: string }) {
  const { data } = usePartArrival(orderId);
  return data ? <PartArrivedBanner data={data} onDone={() => {}} /> : null;
}

describe("usePartArrival", () => {
  it("loads the job's alert", async () => {
    routes["/part-arrivals/order/o1"] = ready;
    render(<Hooked orderId="o1" />);
    expect(await screen.findByText("Part arrived: iPhone 13 screen")).toBeTruthy();
    expect(calls[0].url).toBe("/api/part-arrivals/order/o1");
  });
});

function FlagRows({ ids }: { ids: string[] }) {
  const flags = usePartArrivedFlags(ids);
  return <ul>{ids.map((id) => <li key={id} data-testid={id}>{id}<PartArrivedTag parts={flags[id]} /></li>)}</ul>;
}

describe("work orders list flag", () => {
  it("flags only the jobs whose part arrived, naming the part", async () => {
    routes["/part-arrivals/flags"] = { items: { o1: "iPhone 13 screen" } };
    render(<FlagRows ids={["o1", "o2"]} />);
    expect(await screen.findByLabelText("Part arrived: iPhone 13 screen")).toBeTruthy();
    expect(screen.getByTestId("o1").textContent).toContain("Part arrived");
    expect(screen.getByTestId("o2").textContent).not.toContain("Part arrived");
    expect(calls[0].url).toBe(`/api/part-arrivals/flags?ids=${encodeURIComponent("o1,o2")}`);
  });

  it("asks for nothing when no jobs are on screen", () => {
    render(<FlagRows ids={[]} />);
    expect(calls).toEqual([]);
  });
});
