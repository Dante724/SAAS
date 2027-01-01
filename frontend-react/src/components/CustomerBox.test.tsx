// The customer box, state by state and role by role, against a pretend server.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "../api/client";
import CustomerBox from "./CustomerBox";
import { contactBody, newPerson, type ChangeCheck, type ContactsServer, type Customer, type JobLink } from "./customerBox/server";

vi.mock("./NewClientDrawer", () => ({ default: ({ prefillName, prefillPhone, onClose, onCreated, person, draft }: any) => <div>
  <div data-testid="full-form">{prefillName}|{prefillPhone}|</div>
  <div data-testid="full-key">{person.key}</div>
  <button onClick={() => onClose({ name: "Rohan M", phone: "555", email: "r@x.in" })}>Cancel panel</button>
  <div data-testid="full-draft">{draft?.form.notes || ""}</div>
  <button onClick={() => onClose({ name: "Rohan M", phone: "5550199", email: "" }, { form: { notes: "Gate 4" }, auto: null, typed: ["Notes"], has: ["Notes"] })}>Cancel with notes</button>
  <button onClick={() => onCreated({ id: "big1", name: prefillName, phone: prefillPhone, email: null }, { name: prefillName, phone: prefillPhone, email: "" }, null)}>Save panel</button></div> }));

const ANANYA: Customer = { id: "c1", name: "Ananya Iyer", phone: "+91-9777888999", email: null };
const ROHAN = { id: "c2", name: "Rohan Mehta", phone: "+91-9812345670", order_count: 0 };
const DAS = { id: "c3", name: "Rohan Das", phone: "+91-9812377104", order_count: 2 };
const refuse = (status: number, detail: unknown) => new ApiError(status, JSON.stringify({ detail }));
const plan = (extra: Partial<ChangeCheck> = {}): ChangeCheck => ({ from: { id: "c1", name: "Ananya Iyer" }, to: { id: "c2", name: "Rohan Mehta" }, blocked: null, warnings: [], items: null, ...extra });

let server: { [K in keyof ContactsServer]: ReturnType<typeof vi.fn> };
let job: { check: ReturnType<typeof vi.fn>; attach: ReturnType<typeof vi.fn>; isStale: (e: unknown) => boolean };
let onChanged: ReturnType<typeof vi.fn>;

beforeEach(() => {
  server = {
    search: vi.fn(async () => [ROHAN, DAS]),
    byPhone: vi.fn(async () => ({ match: null, in_use: false })),
    create: vi.fn(async (c: any) => ({ id: "new1", ...c })),
  };
  job = {
    check: vi.fn(async (id?: string) => plan(id ? {} : { to: null })),
    attach: vi.fn(async () => {}),
    isStale: (e) => e instanceof ApiError && e.body.includes("stale_order"),
  };
  onChanged = vi.fn();
});

type Extra = Partial<React.ComponentProps<typeof CustomerBox>>;
const show = (customer: Customer | null, extra: Extra = {}) => render(
  <CustomerBox customer={customer} canEdit canCreate server={server as unknown as ContactsServer} job={job as unknown as JobLink} onChanged={onChanged} {...extra} />);
const card = () => screen.getByRole("region", { name: "Customer" });
const find = () => screen.getByRole("combobox", { name: "Find a customer" });
const noCustomer = () => { job.check.mockImplementation(async () => plan({ from: null })); };

describe("a job with no customer", () => {
  it("says so, with the search and + Customer", () => {
    show(null);
    expect(screen.getByRole("heading", { name: "No customer yet" })).toBeInTheDocument();
    expect(find()).toHaveAttribute("placeholder", "Name, phone or email");
    expect(screen.getByRole("button", { name: "Customer" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    expect(card().textContent).not.toMatch(/Walk-in|Unknown customer|New/);
  });

  it("lists matches with phone and past jobs, and offers to add the typed name", async () => {
    const u = userEvent.setup();
    show(null);
    await u.type(find(), "Rohan");
    expect(screen.queryByRole("option")).toBeNull();   // nothing to press until the search answers, so no row moves under the pointer
    await screen.findByRole("option", { name: /Rohan Mehta/ });
    const list = screen.getByRole("listbox", { name: "Customers" });
    const opts = within(list).getAllByRole("option");
    expect(opts[0]).toHaveTextContent("Rohan Mehta+91-9812345670No past jobs");
    expect(opts[1]).toHaveTextContent("Rohan Das+91-98123771042 past jobs");
    expect(opts[2]).toHaveTextContent("Add a customer named Rohan");
    expect(server.search).toHaveBeenLastCalledWith("Rohan");
  });

  it("attaches the picked person at once, with no confirm step", async () => {
    noCustomer();
    const u = userEvent.setup();
    show(null);
    await u.type(find(), "Rohan");
    await u.click(await screen.findByRole("option", { name: /Rohan Mehta/ }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c2", false));
    expect(job.check).toHaveBeenCalledWith("c2");
    expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ id: "c2" }), { added: true });
    expect(screen.queryByText(/Change customer to/)).toBeNull();
  });

  it("works from the keyboard: arrows move, Enter picks, Escape closes the list first", async () => {
    noCustomer();
    const u = userEvent.setup();
    const outer = vi.fn();
    render(<div onKeyDown={outer}><CustomerBox customer={null} canEdit canCreate server={server as any} job={job as any} onChanged={onChanged} /></div>);
    await u.type(find(), "Rohan");
    await screen.findByRole("option", { name: /Rohan Mehta/ });
    expect(screen.getAllByRole("option")[0]).toHaveAttribute("aria-selected", "true");
    await u.keyboard("{ArrowDown}");
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    expect(find()).toHaveAttribute("aria-activedescendant", screen.getAllByRole("option")[1].id);
    await u.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(outer.mock.calls.some((c) => c[0].key === "Escape")).toBe(false);   // the job stayed open
    await u.keyboard("{ArrowDown}{Enter}");
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c3", false));
  });

  it("Enter waits for the search, so it never picks a match for the earlier words", async () => {
    noCustomer();
    let answer!: (h: unknown[]) => void;
    const u = userEvent.setup();
    show(null);
    await u.type(find(), "Rohan");
    await screen.findByRole("option", { name: /Rohan Mehta/ });
    server.search.mockImplementation(() => new Promise((r) => { answer = r; }));
    await u.type(find(), " D{Enter}");
    expect(job.attach).not.toHaveBeenCalled();
    await waitFor(() => expect(server.search).toHaveBeenLastCalledWith("Rohan D"));
    await u.keyboard("{Enter}");
    expect(job.attach).not.toHaveBeenCalled();
    answer([DAS]);
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2));
    await u.keyboard("{Enter}");
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c3", false));
  });

  it("says when nothing matches, and when the search fails", async () => {
    const u = userEvent.setup();
    server.search.mockResolvedValueOnce([]);
    show(null, { canCreate: false });
    await u.type(find(), "Zed");
    expect(await screen.findByText('No customer matches "Zed".')).toBeInTheDocument();
    server.search.mockRejectedValueOnce(new Error("down"));
    await u.type(find(), "x");
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't search Contacts. Try again.");
  });

  it("shows a block instead of attaching", async () => {
    job.check.mockImplementation(async () => plan({ from: null, blocked: { code: "invoice_shared", message: "Invoice INV-7 covers several jobs. Cancel it first, then add the customer.", open: "billing" } }));
    const billing = vi.fn();
    const u = userEvent.setup();
    show(null, { onOpen: { billing } });
    await u.type(find(), "Rohan");
    await u.click(await screen.findByRole("option", { name: /Rohan Mehta/ }));
    expect(await screen.findByRole("heading", { name: "The customer can't be changed yet" })).toHaveFocus();
    expect(job.attach).not.toHaveBeenCalled();
    await u.click(screen.getByRole("button", { name: "Open Billing" }));
    expect(billing).toHaveBeenCalled();
  });
});

describe("adding someone new in the card", () => {
  const openAdd = async (u: ReturnType<typeof userEvent.setup>, typed = "Rohan Mehta") => {
    await u.type(find(), typed);
    await u.click(await screen.findByRole("option", { name: /Add a customer/ }));
  };

  it("carries the typed name over, creates the contact, then attaches it", async () => {
    noCustomer();
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    expect(screen.getByRole("heading", { name: "Add a customer" })).toBeInTheDocument();
    const name = screen.getByLabelText(/^Name/);
    expect(name).toHaveValue("Rohan Mehta");
    expect(name).toHaveFocus();
    expect(screen.getByLabelText(/^Email/)).toHaveAttribute("placeholder", "Optional");
    expect(screen.getByText("Saved to Contacts and added to this job.")).toBeInTheDocument();
    const buttons = within(card()).getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(["More details", "Add customer", "Back"]);
    await u.type(screen.getByLabelText(/^Phone/), "+91-9812345670");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("new1", false));
    expect(server.create).toHaveBeenCalledTimes(1);
    expect(server.create.mock.calls[0][0]).toEqual({ name: "Rohan Mehta", phone: "+91-9812345670", email: "" });
    expect(server.create.mock.calls[0][1].key).toMatch(/^web-/);
    expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ id: "new1", name: "Rohan Mehta" }), { added: true });
  });

  it("a typed number goes into Phone, an email into Email", async () => {
    const u = userEvent.setup();
    const { unmount } = show(null);
    await u.type(find(), "98123 45670");
    await u.click(await screen.findByRole("option", { name: "Add a customer with 98123 45670" }));
    expect(screen.getByLabelText(/^Phone/)).toHaveValue("98123 45670");
    expect(screen.getByLabelText(/^Name/)).toHaveValue("");
    unmount();
    show(null);
    await u.type(find(), "ro@x.in");
    await u.click(await screen.findByRole("option", { name: "Add a customer with ro@x.in" }));
    expect(screen.getByLabelText(/^Email/)).toHaveValue("ro@x.in");
  });

  it("puts the error beside the field and sends nothing", async () => {
    const u = userEvent.setup();
    show(null);
    await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    const name = screen.getByLabelText(/^Name/), phone = screen.getByLabelText(/^Phone/);
    expect(name).toHaveAttribute("aria-invalid", "true");
    expect(document.getElementById(name.getAttribute("aria-describedby")!)).toHaveTextContent("Enter the customer's name.");
    expect(document.getElementById(phone.getAttribute("aria-describedby")!)).toHaveTextContent("Enter a phone number.");
    expect(name).toHaveFocus();
    expect(server.create).not.toHaveBeenCalled();
    await u.type(name, "Ro");
    expect(name).not.toHaveAttribute("aria-invalid");
    await u.type(phone, "9812345670");
    await u.type(screen.getByLabelText(/^Email/), "nope");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(screen.getByText("That email doesn't look right. Check it.")).toBeInTheDocument();
    expect(server.create).not.toHaveBeenCalled();
  });

  it("shows who already has the number, and still lets a new person be added", async () => {
    noCustomer();
    server.byPhone.mockResolvedValue({ match: { id: "c3", name: "Rohan Das", phone: "+91-9812377104" }, in_use: true });
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812377104");
    expect(await screen.findByText("Rohan Das already has this number.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add customer" })).toBeEnabled();
    await u.click(screen.getByRole("button", { name: "Use this customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c3", false));
    expect(server.create).not.toHaveBeenCalled();
  });

  it("says only that the number is in use when it belongs to someone this role can't see", async () => {
    server.byPhone.mockResolvedValue({ match: null, in_use: true });
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812377104");
    expect(await screen.findByText("This number is already in use.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use this customer" })).toBeNull();
  });

  it("when the shop refuses a second contact with the number, offers the one on file", async () => {
    noCustomer();
    server.create.mockRejectedValue(refuse(409, { message: "Rohan Das already has this number.", existing_id: "c3", existing_name: "Rohan Das" }));
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812377104");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(await screen.findByText("Rohan Das already has this number.")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Use this customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c3", false));
  });

  it("never creates the contact twice when attaching fails after creating", async () => {
    noCustomer();
    job.attach.mockRejectedValueOnce(new ApiError(500, JSON.stringify({ detail: "The server had a problem." })));
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    // The new contact stays chosen, with the reason and a way to try again.
    expect(await screen.findByRole("heading", { name: "Add Rohan Mehta to this job?" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The server had a problem.");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledTimes(2));
    expect(job.attach).toHaveBeenLastCalledWith("new1", false);
    expect(server.create).toHaveBeenCalledTimes(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("a double press sends one create", async () => {
    noCustomer();
    let done!: (c: Customer) => void;
    server.create.mockImplementation(() => new Promise<Customer>((r) => { done = r; }));
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    const add = screen.getByRole("button", { name: "Add customer" });
    await u.dblClick(add);
    expect(server.create).toHaveBeenCalledTimes(1);
    expect(add).toBeDisabled();
    done({ id: "new1", name: "Rohan Mehta" });
    await waitFor(() => expect(job.attach).toHaveBeenCalledTimes(1));
  });

  it("offers the full contact form when the shop needs more fields", async () => {
    server.create.mockRejectedValue(new ApiError(422, JSON.stringify({ detail: "Fill in Address" })));
    const u = userEvent.setup();
    show(null);
    await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Fill in Address");
    await u.click(screen.getByRole("button", { name: "More details" }));
    expect(screen.getByTestId("full-form")).toHaveTextContent("Rohan Mehta|9812345670");
  });

  it("More details carries what was typed there and back", async () => {
    const u = userEvent.setup(); show(null); await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    await u.click(screen.getByRole("button", { name: "More details" }));
    expect(screen.getByTestId("full-form")).toHaveTextContent("Rohan Mehta|9812345670|");
    await u.click(screen.getByRole("button", { name: "Cancel panel" }));
    expect(screen.queryByTestId("full-form")).toBeNull();
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Rohan M");
    expect(screen.getByLabelText(/^Phone/)).toHaveValue("555");
    expect(screen.getByLabelText(/^Email/)).toHaveValue("r@x.in");
  });

  it("the full form and the small one send the same person, so a retry through the other is never someone else", async () => {
    noCustomer(); job.attach.mockRejectedValueOnce(new ApiError(500, JSON.stringify({ detail: "Down." })));
    const u = userEvent.setup(); show(null); await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    await u.click(screen.getByRole("button", { name: "More details" })); const key = screen.getByTestId("full-key").textContent;
    await u.click(screen.getByRole("button", { name: "Save panel" }));
    await screen.findByText("Down."); await u.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.queryByRole("button", { name: "Go on" })).toBeNull(); await u.click(screen.getByRole("button", { name: "Customer" }));
    expect(screen.getByLabelText(/^Phone/)).toHaveValue("9812345670");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(server.create).toHaveBeenCalledTimes(1)); expect(server.create.mock.calls[0][1].key).toBe(key);
  });

  it.each(["Back", "Escape"])("%s keeps what was typed for the next + Customer; Discard and picking someone drop it", async (how) => {
    noCustomer(); const pending = vi.fn(), u = userEvent.setup(); show(null, { onPending: pending }); await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "98123"); expect(pending).toHaveBeenLastCalledWith(expect.any(Function), false);
    const away = () => (how === "Back" ? u.click(screen.getByRole("button", { name: "Back" })) : u.keyboard("{Escape}"));
    await away(); expect(screen.getByText("Not on this job yet: Rohan Mehta")).toBeInTheDocument(); expect(pending).toHaveBeenLastCalledWith(null, true);
    await u.click(screen.getByRole("button", { name: "Customer" }));
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Rohan Mehta"); expect(screen.getByLabelText(/^Phone/)).toHaveValue("98123");
    await away(); await u.click(screen.getByRole("button", { name: "Discard" })); expect(pending).toHaveBeenLastCalledWith(null, false);
    await u.click(screen.getByRole("button", { name: "Customer" })); expect(screen.getByLabelText(/^Name/)).toHaveValue("");
    await u.type(screen.getByLabelText(/^Name/), "Zed"); await away();
    await u.type(find(), "Rohan"); await u.click(await screen.findByRole("option", { name: /Rohan Das/ }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c3", false)); expect(pending).toHaveBeenLastCalledWith(null, false);
  });

  it("with someone waiting, the search offers both: going on with them, and someone else, asked first", async () => {
    server.search.mockResolvedValue([]);
    const u = userEvent.setup(); show(null); await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.type(screen.getByLabelText(/^Name/), "Al"); await u.type(screen.getByLabelText(/^Phone/), "98123"); await u.click(screen.getByRole("button", { name: "Back" }));
    const other = async () => { await u.clear(find()); await u.type(find(), "Bob"); await u.click(await screen.findByRole("option", { name: "Add a customer named Bob" })); };
    await u.type(find(), "Bob"); await u.click(await screen.findByRole("option", { name: "Go on adding Al" })); expect(screen.getByLabelText(/^Name/)).toHaveValue("Al");
    await u.click(screen.getByRole("button", { name: "Back" }));
    await other(); await u.click(await screen.findByRole("button", { name: "Keep Al" })); expect(screen.getByText("Not on this job yet: Al")).toBeInTheDocument();
    await other(); await u.click(await screen.findByRole("button", { name: "Discard and add" }));
    expect(await screen.findByLabelText(/^Name/)).toHaveValue("Bob"); expect(screen.getByLabelText(/^Phone/)).toHaveValue("");
  });

  it("Discard of someone who was saved already says they are in Contacts", async () => {
    const u = userEvent.setup(); show(ANANYA); await u.click(screen.getByRole("button", { name: "Change" })); await u.click(await screen.findByRole("button", { name: "Customer" }));
    await u.type(screen.getByLabelText(/^Name/), "Al"); await u.type(screen.getByLabelText(/^Phone/), "98123"); await u.click(screen.getByRole("button", { name: "Add customer" }));
    await screen.findByRole("heading", { name: /Change customer to/ }); expect(screen.queryByText(/Not on this job yet/)).toBeNull();
    await u.click(screen.getByRole("button", { name: "Back" })); expect(screen.getByText("Not on this job yet: Al")).toBeInTheDocument(); expect(screen.queryByText(/Not added/)).toBeNull();
    await u.click(screen.getByRole("button", { name: "Discard" })); expect(screen.getByText("Al stays in Contacts.")).toBeInTheDocument(); expect(screen.queryByText(/Not on this job/)).toBeNull();
  });

  it("the next person never goes under the last one's key: after Discard, emptied fields, or another name and number", async () => {
    server.create.mockRejectedValue(new ApiError(500, JSON.stringify({ detail: "Down." })));
    const u = userEvent.setup(); show(null); await u.click(screen.getByRole("button", { name: "Customer" }));
    const name = () => screen.getByLabelText(/^Name/), phone = () => screen.getByLabelText(/^Phone/), keys: string[] = [];
    const send = async () => { const n = server.create.mock.calls.length; await u.click(screen.getByRole("button", { name: "Add customer" })); await waitFor(() => expect(server.create).toHaveBeenCalledTimes(n + 1)); await screen.findByText("Down."); keys.push(server.create.mock.calls[n][1].key); };
    await u.type(name(), "Al"); await u.type(phone(), "98123"); await send();
    await u.type(phone(), "4"); await send(); expect(keys[1]).toBe(keys[0]);      // a corrected number is the same person
    await u.clear(name()); await u.clear(phone()); await u.tab(); await u.type(name(), "Bo"); await u.type(phone(), "55501"); await send(); expect(keys[2]).not.toBe(keys[0]);
    await u.click(screen.getByRole("button", { name: "Back" })); await u.click(screen.getByRole("button", { name: "Discard" })); await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.type(name(), "Cy"); await u.type(phone(), "55502"); await send(); expect(new Set(keys).size).toBe(3);
    const p = newPerson(), a = contactBody({ name: "Al", phone: "1234", email: "" }, undefined, p).add_key;
    expect(contactBody({ name: "Alan", phone: "1234", email: "" }, undefined, p).add_key).toBe(a); expect(contactBody({ name: "Bo", phone: "5678", email: "" }, undefined, p).add_key).not.toBe(a);
  });

  it("a reply after the job was closed chooses nobody", async () => {
    noCustomer(); let done!: (c: Customer) => void; server.create.mockImplementation(() => new Promise<Customer>((r) => { done = r; }));
    const u = userEvent.setup(), { unmount } = show(null); await openAdd(u);
    await u.type(screen.getByLabelText(/^Phone/), "9812345670"); await u.click(screen.getByRole("button", { name: "Add customer" }));
    unmount(); done({ id: "new1", name: "Rohan Mehta" }); await new Promise((r) => setTimeout(r, 20));
    expect(job.attach).not.toHaveBeenCalled(); expect(onChanged).not.toHaveBeenCalled();
  });

  it("says what else the shop requires before saving, and leads to More details", async () => {
    const u = userEvent.setup(); show(null, { server: { ...server, needs: async () => ({ email: true, more: ["Address", "Lead source"] }) } }); await openAdd(u);
    expect(await screen.findByText("This shop also asks for Address, Lead source. They are under More details.")).toBeInTheDocument();
    await u.type(screen.getByLabelText(/^Phone/), "9812345670");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(screen.getByText("Enter an email.")).toBeInTheDocument();
    await u.type(screen.getByLabelText(/^Email/), "ro@x.in");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Address, Lead source under More details.");
    expect(screen.getByRole("button", { name: "More details" })).toHaveFocus();
    expect(server.create).not.toHaveBeenCalled();
  });

  it("Back and Escape return to the search", async () => {
    const u = userEvent.setup();
    show(null);
    await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("heading", { name: "No customer yet" })).toBeInTheDocument();
    expect(find()).toHaveFocus();
    await u.click(screen.getByRole("button", { name: "Customer" }));
    await u.keyboard("{Escape}");
    expect(screen.getByRole("heading", { name: "No customer yet" })).toBeInTheDocument();
  });
});

describe("a job with a customer", () => {
  it("shows name, phone, No email and the money, with Change and the open icon", async () => {
    const open = vi.fn();
    const u = userEvent.setup();
    show(ANANYA, { onOpenContact: open, money: <span>₹700 due on this job</span> });
    expect(screen.getByRole("link", { name: "+91-9777888999" })).toHaveAttribute("href", "tel:+919777888999");
    expect(screen.getByText("No email")).toBeInTheDocument();
    expect(screen.getByText("₹700 due on this job")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Ananya Iyer" }));
    await u.click(screen.getByRole("button", { name: "Open Ananya Iyer in Contacts" }));
    expect(open).toHaveBeenCalledTimes(2);
  });

  it("shows the email as a link when there is one", () => {
    show({ ...ANANYA, email: "ananya@example.com" });
    expect(screen.getByRole("link", { name: "ananya@example.com" })).toHaveAttribute("href", "mailto:ananya@example.com");
  });

  it("Change checks for blocks first, then opens the search with the old customer kept", async () => {
    const u = userEvent.setup();
    show(ANANYA);
    await u.click(screen.getByRole("button", { name: "Change" }));
    expect(job.check).toHaveBeenCalledWith();
    expect(await screen.findByText("Change customer")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Ananya Iyer" })).toBeInTheDocument();
    expect(screen.getByText("Stays on the job until you confirm someone else.")).toBeInTheDocument();
    expect(find()).toHaveFocus();
    expect(within(card()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Customer", "Back"]);
    await u.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "Change" })).toHaveFocus();
    expect(job.attach).not.toHaveBeenCalled();
  });

  it("is blocked as soon as Change is pressed, with the server's words and the way to fix it", async () => {
    job.check.mockResolvedValue(plan({ to: null, blocked: { code: "paid", message: "Ananya Iyer already paid ₹2,000 on this job. Refund it, change the customer, then take the payment again.", open: "billing" } }));
    const billing = vi.fn(), wide = vi.fn();
    const u = userEvent.setup();
    show(ANANYA, { onOpen: { billing }, onWide: wide });
    await u.click(screen.getByRole("button", { name: "Change" }));
    expect(await screen.findByRole("heading", { name: "The customer can't be changed yet" })).toBeInTheDocument();
    expect(screen.getByText(/already paid ₹2,000 on this job/)).toBeInTheDocument();
    expect(within(card()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Open Billing", "Back"]);
    expect(wide).toHaveBeenLastCalledWith(true);
    await u.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument();
    expect(wide).toHaveBeenLastCalledWith(false);
  });

  it("a block on the services tab says Open Work & parts; one this role can't open has no button", async () => {
    job.check.mockResolvedValue(plan({ to: null, blocked: { code: "redemption", message: "Ananya Iyer's coupon is used on this job.", open: "work" } }));
    const work = vi.fn();
    const u = userEvent.setup();
    const { unmount } = show(ANANYA, { onOpen: { work } });
    await u.click(screen.getByRole("button", { name: "Change" }));
    await u.click(await screen.findByRole("button", { name: "Open Work & parts" }));
    expect(work).toHaveBeenCalled();
    unmount();
    job.check.mockResolvedValue(plan({ to: null, blocked: { code: "paid", message: "Paid already.", open: "billing" } }));
    show(ANANYA, { onOpen: { work } });
    await u.click(screen.getByRole("button", { name: "Change" }));
    await screen.findByText("Paid already.");
    expect(within(card()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Back"]);
  });

  const toConfirm = async (u: ReturnType<typeof userEvent.setup>) => {
    await u.click(screen.getByRole("button", { name: "Change" }));
    await u.type(await screen.findByRole("combobox"), "Rohan");
    await u.click(await screen.findByRole("option", { name: /Rohan Mehta/ }));
    return screen.findByRole("heading", { name: "Change customer to Rohan Mehta?" });
  };

  it("asks before changing, with the warnings in amber and the owner question", async () => {
    job.check.mockImplementation(async (id?: string) => plan(id ? {
      warnings: [{ code: "approved", message: "Ananya approved this work. Rohan has not, so ask them before you go on." }, { code: "plan_cover", message: "Work covered by Ananya's plan goes back to full price." }],
      items: { label: "Apple MacBook Pro 14", count: 1 } } : { to: null }));
    const u = userEvent.setup();
    show(ANANYA);
    expect(await toConfirm(u)).toHaveFocus();
    expect(screen.getByText("This job is for Ananya Iyer now. Prices stay as they are.")).toBeInTheDocument();
    expect(screen.getByText(/Ananya approved this work/)).toHaveClass("text-amber-800");
    expect(screen.getByText(/goes back to full price/)).toHaveClass("text-amber-800");
    const group = screen.getByRole("radiogroup", { name: "Who owns the Apple MacBook Pro 14?" });
    const keep = within(group).getByRole("radio", { name: /Ananya Iyer still owns it.*Only this job changes\./ });
    const move = within(group).getByRole("radio", { name: /Rohan Mehta owns it now.*It moves to Rohan Mehta's devices\./ });
    expect(keep).toBeChecked();
    expect(within(card()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Change customer", "Back"]);
    expect(job.attach).not.toHaveBeenCalled();
    await u.click(move);
    await u.click(screen.getByRole("button", { name: "Change customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c2", true));
    expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ id: "c2" }), { added: false });
  });

  it("keeps the owner by default, and words several items in the plural", async () => {
    job.check.mockImplementation(async (id?: string) => plan(id ? { items: { label: "Apple MacBook Pro 14", count: 3 } } : { to: null }));
    const u = userEvent.setup();
    show(ANANYA);
    await toConfirm(u);
    const group = screen.getByRole("radiogroup", { name: "Who owns the 3 items on this job?" });
    expect(within(group).getByRole("radio", { name: /Ananya Iyer still owns them/ })).toBeChecked();
    expect(within(group).getByRole("radio", { name: /Rohan Mehta owns them now.*They move to Rohan Mehta's devices\./ })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Change customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("c2", false));
  });

  it("has no owner question when the server sends no items", async () => {
    const u = userEvent.setup();
    show(ANANYA);
    await toConfirm(u);
    expect(screen.queryByRole("radiogroup")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Back" }));
    expect(find()).toHaveValue("Rohan");   // what was typed is still there
    expect(job.attach).not.toHaveBeenCalled();
  });

  it("someone else saved the job first: keeps the pick and the answer, reloads, and lets them press again", async () => {
    job.check.mockImplementation(async (id?: string) => plan(id ? { items: { label: "Apple MacBook Pro 14", count: 1 } } : { to: null }));
    job.attach.mockRejectedValueOnce(refuse(409, { code: "stale_order", message: "Someone else saved this job." }));
    const onStale = vi.fn();
    const u = userEvent.setup();
    show(ANANYA, { onStale });
    await toConfirm(u);
    await u.click(screen.getByRole("radio", { name: /Rohan Mehta owns it now/ }));
    await u.click(screen.getByRole("button", { name: "Change customer" }));
    expect(await screen.findByText(/Someone else saved this job while you had it open\. It has been reloaded with their changes\. Press Change customer again\./)).toBeInTheDocument();
    expect(onStale).toHaveBeenCalledTimes(1);
    expect(onChanged).not.toHaveBeenCalled();
    expect(screen.getByRole("heading", { name: "Change customer to Rohan Mehta?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Rohan Mehta owns it now/ })).toBeChecked();
    await u.click(screen.getByRole("button", { name: "Change customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledTimes(2));
    expect(job.attach).toHaveBeenLastCalledWith("c2", true);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("a refusal on saving shows the block; a double press saves once", async () => {
    let fail!: (e: unknown) => void;
    job.attach.mockImplementation(() => new Promise((_r, rej) => { fail = rej; }));
    const u = userEvent.setup();
    show(ANANYA);
    await toConfirm(u);
    await u.dblClick(screen.getByRole("button", { name: "Change customer" }));
    expect(job.attach).toHaveBeenCalledTimes(1);
    fail(refuse(409, { code: "paid", message: "Ananya Iyer already paid on this job.", open: "billing" }));
    expect(await screen.findByRole("heading", { name: "The customer can't be changed yet" })).toBeInTheDocument();
    expect(screen.getByText("Ananya Iyer already paid on this job.")).toBeInTheDocument();
  });

  it("when the check itself fails, says so and offers Try again", async () => {
    const u = userEvent.setup();
    show(ANANYA);
    await u.click(screen.getByRole("button", { name: "Change" }));
    job.check.mockRejectedValueOnce(new ApiError(0, "No connection. Check your internet and try again."));
    await u.type(await screen.findByRole("combobox"), "Rohan");
    await u.click(await screen.findByRole("option", { name: /Rohan Mehta/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No connection. Check your internet and try again.");
    await u.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Change customer" })).toBeInTheDocument();
    expect(job.attach).not.toHaveBeenCalled();
  });

  it("adding someone new while changing goes to the confirm step", async () => {
    const u = userEvent.setup();
    show(ANANYA);
    await u.click(screen.getByRole("button", { name: "Change" }));
    await u.click(await screen.findByRole("button", { name: "Customer" }));
    expect(screen.getByText("Saved to Contacts. You confirm the change next.")).toBeInTheDocument();
    await u.type(screen.getByLabelText(/^Name/), "Meera Nair");
    await u.type(screen.getByLabelText(/^Phone/), "9000000001");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(await screen.findByRole("heading", { name: "Change customer to Meera Nair?" })).toBeInTheDocument();
    expect(job.attach).not.toHaveBeenCalled();
    // Back must not land on a form that could add Meera a second time.
    await u.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.queryByLabelText(/^Name/)).toBeNull();
    expect(find()).toBeInTheDocument();
  });
});

describe("someone typed in and closed again on a job with a customer", () => {
  it("is shown on the card, waits, and goes on or goes away", async () => {
    const pending = vi.fn(), u = userEvent.setup(); show(ANANYA, { onPending: pending });
    await u.click(screen.getByRole("button", { name: "Change" })); await u.click(await screen.findByRole("button", { name: "Customer" }));
    await u.type(screen.getByLabelText(/^Name/), "Al"); await u.keyboard("{Escape}{Escape}");
    expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument(); expect(screen.getByText("Not on this job yet: Al")).toBeInTheDocument(); expect(pending).toHaveBeenLastCalledWith(null, true);
    await u.click(screen.getByRole("button", { name: "Discard" })); expect(screen.queryByText(/Not on this/)).toBeNull(); expect(pending).toHaveBeenLastCalledWith(null, false); expect(server.create).not.toHaveBeenCalled();
  });
});

describe("roles", () => {
  it("without Edit work orders there is no Change and no search", () => {
    const { unmount } = show(ANANYA, { canEdit: false });
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    unmount();
    show(null, { canEdit: false });
    expect(screen.getByRole("heading", { name: "No customer yet" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(within(card()).queryAllByRole("button")).toHaveLength(0);
  });

  it("without Create contacts there is no + Customer and no Add a customer named", async () => {
    const u = userEvent.setup();
    show(null, { canCreate: false });
    expect(screen.queryByRole("button", { name: "Customer" })).toBeNull();
    await u.type(find(), "Rohan");
    await screen.findByRole("option", { name: /Rohan Mehta/ });
    expect(screen.queryByRole("option", { name: /Add a customer/ })).toBeNull();
  });

  it("with customer details hidden, phone, email and money are not shown", () => {
    show({ ...ANANYA, email: "ananya@example.com" }, { infoHidden: true, money: <span>₹700 due on this job</span> });
    expect(screen.getByRole("heading", { name: "Ananya Iyer" })).toBeInTheDocument();
    expect(card().textContent).not.toMatch(/9777888999|ananya@|No email|No phone|700/);
  });
});

describe("in the create form (no job)", () => {
  it("hands the pick straight back", async () => {
    const u = userEvent.setup();
    render(<CustomerBox customer={null} canEdit canCreate server={server as any} onChanged={onChanged} />);
    await u.type(find(), "Rohan");
    await u.click(await screen.findByRole("option", { name: /Rohan Das/ }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ id: "c3" }), { added: true }));
  });
});

describe("details left in the full form", () => {
  const type = async () => {
    const u = userEvent.setup(); noCustomer(); server.needs = vi.fn(async () => ({ email: false, more: ["Notes"] })) as any; show(null);
    await u.click(screen.getByRole("button", { name: "Customer" })); await screen.findByText(/also asks for Notes/);
    await u.click(screen.getByRole("button", { name: "More details" })); await u.click(screen.getByRole("button", { name: "Cancel with notes" }));
    return u;
  };
  it("are named, there again, count for what the shop requires, and are saved with the small form", async () => {
    const u = await type();
    expect(screen.getByText("Also saved: Notes")).toBeInTheDocument(); expect(screen.queryByText(/also asks for/)).toBeNull();
    await u.click(screen.getByRole("button", { name: "More details" })); expect(screen.getByTestId("full-draft")).toHaveTextContent("Gate 4");
    await u.click(screen.getByRole("button", { name: "Cancel with notes" }));
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(job.attach).toHaveBeenCalledWith("new1", false));
    expect(server.create).toHaveBeenCalledWith({ name: "Rohan M", phone: "5550199", email: "" }, expect.objectContaining({ key: expect.any(String) }), { notes: "Gate 4" });
  });
  it("wait through Back, and go with Discard", async () => {
    const u = await type();
    await u.click(screen.getByRole("button", { name: "Discard" })); expect(screen.getByRole("button", { name: "More details" })).toHaveFocus(); expect(screen.getByText(/also asks for Notes/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "More details" })); expect(screen.getByTestId("full-draft")).toBeEmptyDOMElement();
    await u.click(screen.getByRole("button", { name: "Cancel with notes" })); await u.click(screen.getByRole("button", { name: "Back" })); await u.click(screen.getByRole("button", { name: "Customer" }));
    expect(screen.getByText("Also saved: Notes")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Back" })); await u.click(screen.getByRole("button", { name: "Discard" })); await u.click(screen.getByRole("button", { name: "Customer" }));
    expect(screen.queryByText(/Also saved/)).toBeNull(); expect(screen.getByLabelText(/^Name/)).toHaveValue("");
  });
});
