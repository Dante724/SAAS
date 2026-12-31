// The create form as one screen: the customer rule, someone new typed in place, their history on the
// right, tabs that keep what was typed, and a question before anything typed is lost.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";

const perms = vi.hoisted(() => ({ off: new Set<string>() }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (p: string) => !perms.off.has(p), me: null }), hasFeature: () => false }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));

import CreateOrderDrawer from "./CreateOrderDrawer";
import { _resetNotices } from "../../lib/notice";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const sys = (key: string, extra: object = {}) => ({ ref: `sys:${key}`, kind: "system", key, label: key, visible: true, required: false, require: "", ...extra });
const NEEDS = sys("client", { label: "Customer", required: true, require: "intake" });
const REST = ["asset", "complaint", "priority", "manager", "assignee", "scheduled_for"].map((k) => sys(k));
const CODE = { id: "f1", field_key: "passcode", field_label: "Passcode", field_type: "text", required: true, locked_code: true };
const CHARGER = { id: "f2", field_key: "accessories", field_label: "Accessories received", field_type: "multiselect", options: ["Charger", "Case"] };
const cf = (field: any) => ({ ref: `cf:${field.id}`, kind: "custom", key: field.field_key, label: field.field_label, visible: true, required: !!field.required, require: field.required ? "intake" : "", field });
const ANA = { id: "c1", name: "Ana Ruiz", phone: "555 0101" };
const HISTORY = { id: "c1", name: "Ana Ruiz", since: "2025-03-02T10:00:00Z", jobs: 3, watch_out: "Prefers a text.", balance: 0,
  warranties: [{ order_id: "o2", order_number: "WO-2", until: "2030-02-12", device_id: "d1", item: "Apple MacBook", what: "Battery replaced" }],
  past_jobs: [{ id: "o2", order_number: "WO-2", what: "Battery replaced", item: "Apple MacBook", total: 4200, created_at: "2026-08-12T10:00:00Z" }] };
const MAC = { id: "d1", brand: "Apple", model: "MacBook", serial: "SN1", client: ANA, owner_type: "client", same_client: true, exact: false, jobs: 1, recent_jobs: [] };

let layout: any = { items: [NEEDS, ...REST] }, bodies: any[] = [], added: any[] = [], owner: any = null, contactFails: Response | null = null, orderFails = 0, historyFails = false, orderRefusal: Response | null = null;
beforeEach(() => {
  layout = { items: [NEEDS, ...REST] }; bodies = []; added = []; owner = null; contactFails = null; orderFails = 0; historyFails = false; orderRefusal = null; perms.off.clear(); localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const post = init?.method === "POST" ? JSON.parse(String(init.body || "{}")) : null;
    if (post && url === "/api/orders") { bodies.push(post); if (orderRefusal) return orderRefusal; if (orderFails) { orderFails--; return reply({ detail: "Down for a moment." }, 500); } return reply({ id: "o1", order_number: "WO-31", ...(post.new_client ? { client: { id: "new1", name: post.new_client.name } } : {}) }); }
    if (post && url === "/api/clients") { added.push(post); return contactFails || reply({ id: "new1", name: post.name }, 201); }
    if (url === "/api/assets/generate-serial") return reply({ serial: "DEV-000001" });
    if (url === "/api/forms/types") return reply({ items: [{ id: "t1", name: "Repair", default_asset_type: "Vehicle", sched_default_duration: 90 }, { id: "t2", name: "Check-up" }] });
    if (url.startsWith("/api/forms/layout?form=order")) return reply(layout);
    if (url.startsWith("/api/forms/layout")) return reply({ items: [] });
    if (url.startsWith("/api/forms/types/")) return reply({ items: layout.items.filter((i: any) => i.field).map((i: any) => i.field) });
    if (url.startsWith("/api/clients/by-phone")) return reply({ match: owner, in_use: !!owner });
    if (url === "/api/clients/c1/job-history") return historyFails ? reply({ detail: "Down." }, 500) : reply(HISTORY);
    if (url === "/api/clients/new1/job-history") return reply({ ...HISTORY, id: "new1", name: "Rohan Mehta", jobs: 0, watch_out: null, warranties: [], past_jobs: [] });
    if (url.startsWith("/api/clients?")) return reply({ items: [{ ...ANA, order_count: 3, devices: [{ brand: "Apple", model: "MacBook" }] }] });
    if (url.startsWith("/api/assets/lookup")) return reply({ items: url.includes("client_id=c1") ? [MAC] : [], more: false });
    if (url.startsWith("/api/checklist-templates")) return reply({ items: [{ id: "k1", name: "Phone intake", items: [1, 2] }] });
    return reply({ items: [] });
  }));
});
afterEach(() => { _resetNotices(); vi.unstubAllGlobals(); });

const Where = () => { const l = useLocation(); return <output data-testid="where">{l.pathname + l.search}</output>; };
const show = (props: Partial<React.ComponentProps<typeof CreateOrderDrawer>> = {}) => {
  const onClose = vi.fn(), onCreated = vi.fn();
  render(<MemoryRouter><CreateOrderDrawer onClose={onClose} onCreated={onCreated} {...props} /><Where /></MemoryRouter>);
  return { onClose, onCreated, u: userEvent.setup() };
};
type U = ReturnType<typeof userEvent.setup>;
const find = () => screen.getByRole("combobox", { name: "Find a customer" });
const generate = async (u: U) => { await u.click(screen.getByRole("button", { name: "Generate" })); await screen.findByDisplayValue("DEV-000001"); };
const create = (u: U, noun = "work order") => u.click(screen.getByRole("button", { name: `Create ${noun}` }));
const ready = () => screen.findByText("required", { selector: "h3 *" });
const panel = () => screen.getByRole("complementary", { name: "Customer history" });

describe("the customer rule", () => {
  it("asks for a customer, says so, puts the cursor there, and the message goes once someone is chosen", async () => {
    const { u } = show(); await ready(); await generate(u);
    await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a customer first, or add a new one.");
    expect(bodies).toHaveLength(0);
    await waitFor(() => expect(find()).toHaveFocus());
    await u.type(find(), "Ana"); await u.click(await screen.findByRole("option", { name: /Ana Ruiz/ }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByRole("button", { name: "Change" })).toHaveFocus();       // not dropped back to the page
    await create(u);
    await waitFor(() => expect(bodies[0]).toMatchObject({ client_id: "c1", type_id: "t1" }));
  });

  it("a shop that made it optional can save without one, and the form says it is optional", async () => {
    layout = { items: [sys("client"), ...REST] };
    const { u, onClose } = show();
    expect(await screen.findByText("Optional", { selector: "h3 *" })).toBeInTheDocument(); await generate(u);
    await create(u);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodies[0].client_id).toBeNull();
  });

  it("tells a shop when the rule starts for it", async () => {
    layout = { items: [sys("client"), ...REST], customer_required_from: "2027-01-13" };
    show();
    expect(await screen.findByText(/From Jan 13, 2027, every repair job will need a customer/)).toBeInTheDocument();
  });

  it("the shop's own item needs no customer", async () => {
    const own = { ...MAC, id: "d5", client: null, owner_type: "company", exact: true };
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (url.startsWith("/api/assets/lookup") && url.includes("LOAN") ? reply({ items: [own], more: false }) : real(url, init))));
    const { u } = show(); await ready();
    await u.type(document.getElementById("item-number")!, "LOAN"); await u.click(await screen.findByRole("option", { name: /Apple MacBook/ }));
    await create(u);
    await waitFor(() => expect(bodies[0]).toMatchObject({ client_id: null, device_id: "d5" }));
  });
});

describe("the date", () => {
  it("is called what the open job calls it, in the message too", async () => {
    layout = { items: [sys("client"), ...REST.filter((i: any) => i.key !== "scheduled_for"), sys("scheduled_for", { label: "Booked for", required: true, require: "intake" })] };
    const { u } = show(); await screen.findByText("Optional", { selector: "h3 *" }); await generate(u);
    expect(screen.getAllByText("Booked for").length).toBeGreaterThan(0);
    expect(screen.queryByText("Scheduled for")).toBeNull();
    await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Booked for");
    expect(bodies).toHaveLength(0);
  });
});

describe("someone new", () => {
  const typeNew = async (u: U) => {
    await u.type(find(), "5550199"); await u.click(await screen.findByRole("option", { name: /Add a customer with 5550199/ }));
    expect(screen.getByLabelText(/^Phone/)).toHaveValue("5550199");
    await u.type(screen.getByLabelText(/^Name/), "Rohan Mehta");
  };

  it("goes with the job in one request; a retry is the same request", async () => {
    orderFails = 1;
    const { u, onCreated } = show(); await ready(); await typeNew(u); await generate(u);
    expect(within(panel()).getByText("Rohan Mehta")).toBeInTheDocument();
    expect(within(panel()).getByText(/No one else has this phone number\. Rohan's devices/)).toBeInTheDocument();
    await create(u);
    expect(await screen.findByRole("alert")).toHaveTextContent("Down for a moment.");
    await create(u);
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(added).toHaveLength(0);                 // nobody is saved on their own before the job is
    expect(bodies).toHaveLength(2); expect(bodies[1]).toEqual(bodies[0]);
    expect(bodies[0]).toMatchObject({ client_id: null, new_client: { name: "Rohan Mehta", phone: "5550199", email: null } });
  });

  it("typed over a chosen customer, is who the job is for", async () => {
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    await u.click(screen.getByRole("button", { name: "Change" })); await typeNew(u);
    expect(within(panel()).getByText("Rohan Mehta")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ client_id: null, new_client: { name: "Rohan Mehta" } });
    // the same after "Save and create another", which keeps the last customer
    expect(await screen.findByRole("button", { name: "Change" })).toBeInTheDocument();
    await generate(u); await create(u);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1].client_id).toBe("new1"); expect(bodies[1]).not.toHaveProperty("new_client");
  });

  it("going back to the chosen customer sends that one", async () => {
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    await u.click(screen.getByRole("button", { name: "Change" })); await typeNew(u);
    await u.click(screen.getByRole("button", { name: "Search instead" }));
    await u.click(screen.getByRole("button", { name: "Keep Ana Ruiz" }));
    await create(u);
    await waitFor(() => expect(bodies[0]?.client_id).toBe("c1"));
    expect(bodies[0]).not.toHaveProperty("new_client");
  });

  it("an item on file doesn't replace the person being typed in", async () => {
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (url.startsWith("/api/assets/lookup") ? reply({ items: [MAC], more: false }) : real(url, init))));
    const { u } = show(); await ready(); await typeNew(u);
    await u.type(document.getElementById("item-number")!, "SN1"); await u.click(await screen.findByRole("option", { name: /Apple MacBook/ }));
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Rohan Mehta");
    await u.click(screen.getByLabelText("Rohan Mehta is the new owner"));
    await create(u);
    await waitFor(() => expect(bodies[0]).toMatchObject({ device_id: "d1", asset_new_owner: true, new_client: { name: "Rohan Mehta" } }));
  });

  it("a number the shop allows only once offers the person on file, and the job isn't made", async () => {
    orderRefusal = reply({ detail: { about: "customer", message: "Ana Ruiz already has this number.", existing_id: "c1", existing_name: "Ana Ruiz" } }, 409);
    const { u } = show(); await ready(); await typeNew(u); await generate(u); await create(u);
    expect(await screen.findByText("Ana Ruiz already has this number.")).toBeInTheDocument();
    orderRefusal = null;
    await u.click(screen.getByRole("button", { name: "Use this customer" })); await create(u);
    await waitFor(() => expect(bodies.at(-1)).toMatchObject({ client_id: "c1" }));
  });

  it.each([true, false])("words left in the search are asked about, not dropped (already chosen: %s)", async (has) => {
    layout = { items: [sys("client"), ...REST] };
    const { u } = show(has ? { prefillClient: ANA } : {}); await screen.findByText("Optional", { selector: "h3 *" }); await generate(u);
    if (has) await u.click(screen.getByRole("button", { name: "Change" }));
    await u.type(find(), "Zed Unknown"); await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent('Choose "Zed Unknown" from the list');
    expect(bodies).toHaveLength(0);
    await u.clear(find()); await create(u);
    await waitFor(() => expect(bodies[0]?.client_id).toBe(has ? "c1" : null));
  });

  it("an unfinished one stops the job and says what is missing", async () => {
    const { u } = show(); await ready(); await generate(u);
    await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.type(screen.getByLabelText(/^Name/), "Rohan");
    await create(u);
    expect(await screen.findByText("Enter a phone number.")).toBeInTheDocument();
    expect(added).toHaveLength(0); expect(bodies).toHaveLength(0);
  });

  it("offers the person who already has the number", async () => {
    owner = { id: "c1", name: "Ana Ruiz" };
    const { u } = show(); await ready(); await typeNew(u);
    await u.click(await screen.findByRole("button", { name: "Use this customer" }));
    expect(await within(panel()).findByText("Until Feb 12, 2030")).toBeInTheDocument();
    expect(screen.queryByLabelText(/^Name/)).toBeNull();
  });

  it("a role that can't add contacts isn't offered it", async () => {
    perms.off.add("can_create_clients");
    show(); await ready();
    expect(screen.queryByRole("button", { name: "Customer" })).toBeNull();
  });
});

describe("the history panel", () => {
  it("shows warranty, watch out, devices and past jobs; Use puts a device on the job", async () => {
    const { u } = show({ prefillClient: ANA }); const p = panel();
    expect(await within(p).findByText("3 past jobs")).toBeInTheDocument();
    expect(within(p).getByText("Since Mar 2025")).toBeInTheDocument();
    expect(within(p).getByText("Prefers a text.")).toBeInTheDocument();
    expect(within(p).getByText("Apple MacBook, $4,200")).toBeInTheDocument();
    await u.click(within(p).getByRole("button", { name: "Use Apple MacBook SN1" }));
    expect(within(p).getByText("On this job")).toBeInTheDocument();
    expect(within(p).getByText(/Battery replaced on this item, WO-2/)).toBeInTheDocument();
    await create(u);
    await waitFor(() => expect(bodies[0].device_id).toBe("d1"));
  });

  it("a history that won't load says so, never stops the job, and can be tried again", async () => {
    historyFails = true;
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    expect(await within(panel()).findByText(/You can still create the job\./)).toBeInTheDocument();
    historyFails = false;
    await u.click(within(panel()).getByRole("button", { name: "Try again" }));
    expect(await within(panel()).findByText("3 past jobs")).toBeInTheDocument();
    await create(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
  });

  it("folds away and stays folded", async () => {
    const { u } = show({ prefillClient: ANA }); await within(panel()).findByText("3 past jobs");
    await u.click(screen.getByRole("button", { name: "Hide customer history" }));
    expect(within(panel()).queryByText("Their devices")).toBeNull();
    expect(localStorage.getItem("ros_create_history_folded")).toBe("1");
    await u.click(screen.getByRole("button", { name: "Show customer history" }));
    expect(within(panel()).getByText("Their devices")).toBeInTheDocument();
  });

  it("a role that can't see contact details gets no phone or money", async () => {
    perms.off.add("can_view_client_info");
    show({ prefillClient: ANA }); await within(panel()).findByText("3 past jobs");
    expect(screen.queryByText("555 0101")).toBeNull();
    expect(screen.queryByText("Nothing owed")).toBeNull();
  });
});

describe("the form", () => {
  it("the group is saved: the job type's usual one until another is chosen", async () => {
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    expect(screen.getByLabelText("Group")).toHaveValue("Vehicle");
    await u.selectOptions(screen.getByLabelText("Group"), "Equipment");
    await create(u);
    await waitFor(() => expect(bodies[0].asset_type).toBe("Equipment"));
  });

  it("an unlock-code field of the shop's own becomes the locked passcode, and is still required", async () => {
    layout = { items: [NEEDS, REST[0], cf(CODE), cf(CHARGER), ...REST.slice(1)] };
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    expect(await screen.findByRole("button", { name: "Accessories received: none chosen" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Passcode")).toBeNull();
    await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Passcode");
    await u.type(screen.getByLabelText(/^Device passcode/), "2580");
    await create(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].device_passcode).toBe("2580");
    expect(JSON.stringify(bodies[0].custom_data)).not.toContain("2580");
  });

  it("a question that depends on the passcode shows once there is one", async () => {
    const tested = { id: "f3", field_key: "tested", field_label: "Unlock tested", field_type: "text", required: true, show_when_field_key: "passcode", show_when_op: "filled" };
    layout = { items: [NEEDS, REST[0], cf({ ...CODE, required: false }), cf(tested), ...REST.slice(1)] };
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    expect(screen.queryByLabelText(/^Unlock tested/)).toBeNull();
    await u.type(screen.getByLabelText(/^Device passcode/), "2580");
    await u.click(screen.getByRole("button", { name: "Create work order" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Unlock tested");
    await u.type(await screen.findByLabelText(/^Unlock tested/), "yes"); await create(u);
    await waitFor(() => expect(bodies[0]?.custom_data).toEqual({ tested: "yes" }));
  });

  it("a form without the item part asks for the passcode itself, masked", async () => {
    layout = { items: [NEEDS, { ...REST[0], visible: false }, cf(CODE), ...REST.slice(1)] };
    const { u } = show({ prefillClient: ANA }); await ready();
    const box = await screen.findByLabelText(/^Passcode/);
    expect(box).toHaveAttribute("type", "password");
    await create(u); expect(screen.getByRole("alert")).toHaveTextContent("Fill in Passcode");
    await u.type(box, "2580"); await create(u);
    await waitFor(() => expect(bodies[0]?.custom_data).toEqual({ passcode: "2580" }));
  });

  it("the duration is the job type's own until changed", async () => {
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    expect(screen.getByLabelText("Hours")).toHaveValue(1); expect(screen.getByLabelText("Minutes")).toHaveValue("30");
    await create(u);
    await waitFor(() => expect(bodies[0]?.duration_min).toBe(90));
  });

  it("tabs keep what was typed, and chosen checklists go with the job", async () => {
    const { u } = show({ prefillClient: ANA }); await ready(); await generate(u);
    await u.type(screen.getByLabelText("What the customer reported"), "Screen cracked");
    await u.click(screen.getByRole("tab", { name: /Checklists/ }));
    await u.selectOptions(await screen.findByLabelText("Add a checklist"), "Phone intake");
    expect(screen.getByRole("tab", { name: /Checklists/ })).toHaveTextContent("1 added");
    await u.click(screen.getByRole("tab", { name: /Details/ }));
    expect(screen.getByLabelText("What the customer reported")).toHaveValue("Screen cracked");
    await create(u);
    await waitFor(() => expect(bodies[0]).toMatchObject({ checklist_template_ids: ["k1"], complaint: "Screen cracked" }));
  });

  it("arrow keys move between the tabs, and each panel is named by its tab", async () => {
    const { u } = show(); await ready();
    screen.getByRole("tab", { name: /Details/ }).focus();
    await u.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: /Work & parts/ })).toHaveFocus();
    expect(screen.getByRole("tabpanel", { name: /Work & parts/ })).toBeVisible();
    await u.keyboard("{Home}");
    expect(screen.getByRole("tab", { name: /Details/ })).toHaveAttribute("aria-selected", "true");
  });

  it("a role that can't add checklists has no such tab", async () => {
    perms.off.add("can_create_checklist");
    show(); await ready();
    expect(screen.queryByRole("tab", { name: /Checklists/ })).toBeNull();
  });

  it("an estimate says what it is, and creates an estimate", async () => {
    const { u } = show({ isEstimate: true, prefillClient: ANA }); await ready(); await generate(u);
    expect(screen.getByRole("heading", { name: "New estimate" })).toBeInTheDocument();
    expect(screen.getByText("Not billed until approved")).toBeInTheDocument();
    expect(screen.getByLabelText("Estimate type")).toBeInTheDocument();
    await create(u, "estimate");
    await waitFor(() => expect(bodies[0].is_estimate).toBe(true));
  });

  it("after creating, a short message opens the job", async () => {
    const { u, onClose } = show({ prefillClient: ANA }); await ready(); await generate(u);
    await create(u);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.getByText("WO-31 created")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/orders?open=o1");
  });

  it("Save and create another keeps the customer and clears the rest", async () => {
    const { u, onClose } = show({ prefillClient: ANA }); await ready(); await generate(u);
    await u.type(screen.getByLabelText("What the customer reported"), "Screen cracked");
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    await waitFor(() => expect(screen.getByLabelText("What the customer reported")).toHaveValue(""));
    expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalled();        // nothing new typed: no question
  });
});

describe("leaving", () => {
  it("closes at once when nothing was typed", async () => {
    const { u, onClose } = show({ prefillClient: ANA }); await ready();
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalled();
  });

  it.each(["Cancel", "Close", "Escape"])("asks before losing what was typed (%s)", async (how) => {
    const { u, onClose } = show(); await ready();
    await u.type(screen.getByLabelText("What the customer reported"), "Screen cracked");
    const go = async () => { if (how === "Escape") await u.keyboard("{Escape}"); else await u.click(screen.getByRole("button", { name: how })); };
    await go();
    let ask = await screen.findByRole("alertdialog");
    expect(ask).toHaveTextContent("Leave without creating the work order?");
    await u.click(within(ask).getByRole("button", { name: "Keep editing" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText("What the customer reported")).toHaveValue("Screen cracked");
    await go(); ask = await screen.findByRole("alertdialog");
    await u.click(within(ask).getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
