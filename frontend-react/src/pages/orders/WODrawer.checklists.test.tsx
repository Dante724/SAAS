// The Checklists tab: every kind of answer, changing and clearing one, who gave it and when, photos,
// what still holds up closing, templates, the older simple list, the closed-job lock, the rights
// on their own, and the tab's amber dot after a change.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: [] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";
import { resetShopTz } from "../../lib/shopTime";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_work", name: "In work", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", sort_order: 2, is_terminal: true },
  { id: "s3", key: "frozen", name: "Frozen", status_group: "in_progress", sort_order: 3, locks_edits: true },
];
let status: string; let items: any[]; let simple: any[]; let sent: { url: string; body: any; method?: string }[];
let templates: any[]; let lists: any[]; let broken: string; let refuse: boolean; let hold: Promise<void> | null; let estimate: boolean;
const listChanged = vi.fn();

beforeEach(() => {
  status = "in_work"; sent = []; listChanged.mockClear();
  items = [
    { id: "i1", label: "Screen", field_kind: "check_result", value: "pass", done: true },
    { id: "i2", label: "Part used", field_kind: "catalog_pick", required: true, value: null, done: false },
  ];
  simple = []; templates = [{ id: "t1", name: "Pickup check" }]; lists = [{ id: "cl1", title: "Intake check" }]; broken = ""; refuse = false; hold = null; estimate = false;
  resetShopTz("UTC", "US");
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (broken && url.includes(broken)) return reply({ detail: "Down" }, 500);
    if (init?.method === "DELETE") { sent.push({ url, body: null, method: "DELETE" }); lists = []; return reply({ ok: true }); }
    if (init?.method === "POST") {
      sent.push({ url, body: JSON.parse(String(init.body)), method: "POST" });
      if (url.endsWith("/checklists")) lists = [{ id: "cl1", title: "Pickup check" }];
      return reply({ id: "f9" });
    }
    if (init?.method === "PATCH") {
      const body = JSON.parse(String(init.body)); sent.push({ url, body });
      const refused = refuse;
      if (hold) await hold;
      if (refused) return reply({ detail: "Not now" }, 422);
      const id = url.split("/").pop();
      const held = items.find((x) => x.id === id);
      if ("was" in body && JSON.stringify(held.value ?? null) !== JSON.stringify(body.was)) return reply({ detail: { code: "answer_changed",
        message: `${held.done_by_name} has changed this answer since you opened it. Yours wasn't saved.` } }, 409);
      if ("done" in body) simple = simple.map((x) => (x.id === id ? { ...x, done: body.done } : x));
      else items = items.map((x) => {
        if (x.id !== id) return x;
        const value = "value" in body ? (body.value?.ref_id ? { ...body.value, name: "Glass back" } : body.value) : x.value;
        const file_ids = [...(x.file_ids || []), ...(body.add_file_ids || [])].filter((f) => !body.remove_file_ids?.includes(f));
        const done = !["", null, undefined].includes(value) && !(Array.isArray(value) && !value.length) || (x.field_kind === "file" && file_ids.length > 0);
        return { ...x, value, file_ids, done, done_by_name: done ? "Priya Patel" : null, done_at: done ? "2025-12-28T09:18:00" : null };
      });
      return reply({ item: ("done" in body ? simple : items).find((x) => x.id === id) });
    }
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/catalog/search")) return reply({ items: [
      { kind: "product", ref_id: "p1", name: "Glass back", price: 40 }, { kind: "bundle", ref_id: "b1", name: "Back kit", price: 90 }] });
    if (url.endsWith("/orders/o1")) return reply({ id: "o1", order_number: "WO-1", status, is_estimate: estimate, lines: [], total: 0,
      checklists_pending: [...items, ...simple].some((x) => x.required && !x.done) });
    if (url.match(/\/checklists\/cl1$/)) return reply({ id: "cl1", title: lists[0]?.title, items });
    if (url.endsWith("/checklists")) return reply({ items: lists });
    if (url.includes("/checklist-templates")) return reply({ items: templates });
    if (url.endsWith("/orders/o1/checklist")) return reply({ items: simple });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied.codes = new Set(); });

async function openTab(heading = "Intake check") {
  render(<MemoryRouter><WODrawer order={{ id: "o1", order_number: "WO-1", status, lines: [] } as any} onClose={() => {}} onChanged={listChanged} /></MemoryRouter>);
  await userEvent.click(await screen.findByRole("tab", { name: /Checklists/ }));
  await screen.findByText(heading);
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const row = (label: string) => within(screen.getByText(label).closest("li")!);
const ok = async () => {
  const notice = await screen.findByRole("alertdialog");
  await userEvent.click(within(notice).getByText("OK"));
  await waitFor(() => expect(notice).not.toBeInTheDocument());
};
const dot = () => screen.queryByText(/required check isn't done/);

describe("Checklists tab", () => {
  it("answers a part or service from the catalogue, and the tab's warning goes at once", async () => {
    await openTab();
    await waitFor(() => expect(dot()).toBeInTheDocument());
    await userEvent.type(screen.getByRole("combobox", { name: "Part used" }), "back");
    await userEvent.click(await screen.findByRole("option", { name: /Glass back/ }));
    expect(sent[0].body).toEqual({ value: { kind: "product", ref_id: "p1" }, was: null });
    expect(await screen.findByText("Glass back")).toBeInTheDocument();
    await waitFor(() => expect(dot()).not.toBeInTheDocument());
    expect(listChanged).toHaveBeenCalledTimes(1);

    await userEvent.click(button("Glass back, change Part used"));
    await userEvent.click(button("Clear Part used"));
    expect(sent[1].body).toEqual({ value: null, was: { kind: "product", ref_id: "p1", name: "Glass back" } });
    await waitFor(() => expect(dot()).toBeInTheDocument());
  });

  it("never lists kits in the part picker", async () => {
    await openTab();
    await userEvent.type(screen.getByRole("combobox", { name: "Part used" }), "back");
    await screen.findByRole("option", { name: /Glass back/ });
    expect(screen.queryByRole("option", { name: /Back kit/ })).not.toBeInTheDocument();
  });

  it("shows a result on the right, with who and when, and lets staff change it", async () => {
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Pass, change Screen" }));
    expect(button("Pass")).toHaveAttribute("aria-pressed", "true");
    expect(button("Pass")).toHaveFocus();
    await userEvent.click(button("Fail"));
    expect(sent[0].body).toEqual({ value: "fail", was: "pass" });
    expect(await screen.findByRole("button", { name: "Fail, change Screen" })).toHaveClass("text-rose-700");
    expect(button("Fail, change Screen")).toHaveFocus();   // the keyboard keeps its place
    expect(row("Screen").getByText(/^Priya Patel, Dec 28.*9:18/)).toBeInTheDocument();
  });

  it("keeps the answer when the chosen one is pressed again or changing is cancelled", async () => {
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Pass, change Screen" }));
    await userEvent.click(button("Pass"));
    await userEvent.click(button("Pass, change Screen"));
    await userEvent.click(button("Cancel"));
    await userEvent.click(button("Pass, change Screen"));
    await userEvent.keyboard("{Escape}");   // leaves the row, not the job
    expect(button("Pass, change Screen")).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it("clears a result", async () => {
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Pass, change Screen" }));
    await userEvent.click(button("Clear Screen"));
    expect(sent[0].body).toEqual({ value: null, was: "pass" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Clear Screen" })).not.toBeInTheDocument());
    expect(button("Pass")).toHaveAttribute("aria-pressed", "false");
  });

  it("offers Pass, Caution, Fail and Unknown, or Yes and No, as one control", async () => {
    items = [{ id: "i1", label: "Speakers", field_kind: "check_result", done: false }, { id: "i2", label: "Signs of liquid", field_kind: "yes_no", done: false }];
    await openTab();
    const names = (g: string) => within(screen.getByRole("group", { name: g })).getAllByRole("button").map((b) => b.textContent);
    expect(names("Speakers answer")).toEqual(["Pass", "Caution", "Fail", "Unknown"]);
    expect(names("Signs of liquid answer")).toEqual(["Yes", "No"]);
    await userEvent.click(button("Yes"));
    expect(sent[0].body).toEqual({ value: "yes", was: null });
    expect(await screen.findByRole("button", { name: "Yes, change Signs of liquid" })).toBeInTheDocument();
  });

  it("saves a typed answer on Enter or on leaving the box, and Escape puts the old one back", async () => {
    items = [{ id: "i1", label: "Battery health", field_kind: "text", done: false }, { id: "i2", label: "Cycles", field_kind: "number", done: false },
      { id: "i3", label: "Bench note", field_kind: "textarea", done: false }];
    await openTab();
    await userEvent.type(screen.getByRole("textbox", { name: "Battery health" }), "87%{Enter}");
    expect(await screen.findByRole("button", { name: "87%, change Battery health" })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("spinbutton", { name: "Cycles" }), "412");
    await userEvent.tab();
    await userEvent.type(screen.getByRole("textbox", { name: "Bench note" }), "One{Enter}Two");
    await userEvent.tab();
    await waitFor(() => expect(sent.map((x) => x.body.value)).toEqual(["87%", "412", "One\nTwo"]));

    await userEvent.click(await screen.findByRole("button", { name: "87%, change Battery health" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Battery health" }), "9{Escape}");
    expect(button("87%, change Battery health")).toBeInTheDocument();   // and the job is still open
    expect(sent).toHaveLength(3);
  });

  it("keeps what was typed when the server refuses it", async () => {
    items = [{ id: "i1", label: "Battery health", field_kind: "text", done: false }];
    refuse = true;
    await openTab();
    await userEvent.type(screen.getByRole("textbox", { name: "Battery health" }), "87%{Enter}");
    expect(await screen.findByText("Not now")).toBeInTheDocument();
    await ok();
    expect(screen.getByLabelText("Battery health")).toHaveValue("87%");
  });

  it("picks one, picks several without losing quick presses, and picks a date", async () => {
    items = [{ id: "i1", label: "Glass", field_kind: "dropdown", options: ["Perfect", "Cracked"], done: false },
      { id: "i2", label: "Came with", field_kind: "multiselect", options: ["Case", "Cable", "Box"], done: false },
      { id: "i3", label: "Bought on", field_kind: "date", done: false }];
    await openTab();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Glass" }), "Cracked");
    expect(await screen.findByRole("button", { name: "Cracked, change Glass" })).toBeInTheDocument();
    fireEvent.click(button("Case")); fireEvent.click(button("Box"));
    await waitFor(() => expect(sent.slice(1).map((x) => x.body.value)).toEqual([["Case"], ["Case", "Box"]]));
    await userEvent.click(await screen.findByRole("button", { name: "Done" }));
    expect(button("Case, Box, change Came with")).toBeInTheDocument();
    await userEvent.click(button(/^Bought on/));
    await userEvent.click(within(screen.getByRole("dialog", { name: "Choose a date" })).getByRole("button", { name: "15" }));
    await waitFor(() => expect(sent.at(-1)!.body.value).toMatch(/^\d{4}-\d\d-15$/));
  });

  it("adds a photo, opens the photos and removes one", async () => {
    items = [{ id: "i1", label: "Photos of the outside", field_kind: "file", required: true, done: false },
      { id: "i2", label: "Keyboard", field_kind: "check_result", value: "fail", done: true, file_ids: ["a", "b"] },
      { id: "i3", label: "Trackpad", field_kind: "check_result", value: "pass", done: true }];
    await openTab();
    expect(row("Photos of the outside").getByText("At least one photo")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Photo, Photos of the outside"), new File(["x"], "a.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(sent.at(-1)!.body).toEqual({ add_file_ids: ["f9"] }));
    expect(await screen.findByRole("button", { name: "1 photo, Photos of the outside" })).toBeInTheDocument();
    expect(screen.getByLabelText("Attach, Trackpad")).toBeInTheDocument();
    expect(screen.queryByLabelText("Attach, Keyboard")).not.toBeInTheDocument();   // "2 photos" stands in its place

    await userEvent.click(button("2 photos, Keyboard"));
    expect(screen.getByLabelText("Attach, Keyboard")).toBeInTheDocument();
    await userEvent.click(button("Remove photo 1, Keyboard"));
    await waitFor(() => expect(sent.at(-1)!.body).toEqual({ remove_file_ids: ["a"] }));
    expect(await screen.findByRole("button", { name: "1 photo, Keyboard" })).toBeInTheDocument();
  });

  describe("what is left before closing", () => {
    beforeEach(() => { items = [{ id: "i1", label: "Screen", field_kind: "check_result", required: true, value: "pass", done: true },
      { id: "i2", label: "Speakers", field_kind: "check_result", required: true, done: false }, { id: "i3", label: "Sticker", field_kind: "yes_no", done: false }]; });
    it("counts the required checks, and stops saying it once they are done", async () => {
      await openTab();
      expect(await screen.findByText("1 required left before this job can close.")).toBeInTheDocument();
      expect(screen.getByText(/^1 of 3 done\./)).toBeInTheDocument();
      await userEvent.click(within(screen.getByRole("group", { name: "Speakers answer" })).getByRole("button", { name: "Pass" }));
      await waitFor(() => expect(screen.queryByText(/required left/)).not.toBeInTheDocument());
      expect(screen.getByText(/^2 of 3 done\./)).toBeInTheDocument();   // the optional one holds nothing up
    });
    it("calls an estimate an estimate", async () => {
      estimate = true;
      await openTab();
      expect(await screen.findByText("1 required left before this estimate can close.")).toBeInTheDocument();
    });
    it("says nothing on a job that is already closed", async () => {
      status = "done";
      await openTab();
      expect(await screen.findByText(/^1 of 3 done\./)).toBeInTheDocument();
      expect(screen.queryByText(/required left/)).not.toBeInTheDocument();
    });
  });

  it("puts a template on the job, and takes a checklist off after asking", async () => {
    lists = [];
    await openTab("No checklists on this job yet");
    expect(button("Apply")).toBeDisabled();
    expect(screen.getByRole("link", { name: "Settings › Checklists" })).toHaveAttribute("href", "/settings?section=checklists");
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Checklist template" }), "Pickup check");
    await userEvent.click(button("Apply"));
    expect(sent[0]).toMatchObject({ method: "POST", body: { template_id: "t1" } });
    await userEvent.click(await screen.findByRole("button", { name: "Remove Pickup check" }));
    await userEvent.click(await screen.findByRole("button", { name: "Remove checklist" }));
    expect(await screen.findByText("No checklists on this job yet")).toBeInTheDocument();
    expect(sent.at(-1)!.method).toBe("DELETE");
  });

  it("mentions Settings only to someone who may open Checklists there", async () => {
    lists = []; denied.codes = new Set(["can_manage_checklist_templates"]);
    await openTab("No checklists on this job yet");
    expect(await screen.findByText("Choose a template above.")).toBeInTheDocument();
    expect(screen.queryByText(/Settings/)).not.toBeInTheDocument();
  });

  it("says when there is no template for this kind of job, and shows no picker", async () => {
    lists = []; templates = [];
    await openTab("No checklists on this job yet");
    expect(await screen.findByText(/There are no checklist templates for this kind of job/)).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Checklist template" })).not.toBeInTheDocument();
  });

  it("doesn't call the job empty when its checklists fail to load", async () => {
    broken = "/orders/o1/checklists";
    await openTab("This job's checklists didn't load.");
    expect(screen.queryByText("No checklists on this job yet")).not.toBeInTheDocument();
    broken = "";
    await userEvent.click(button("Try again"));
    expect(await screen.findByText("Intake check")).toBeInTheDocument();
  });

  it("shows the older simple list and ticks it", async () => {
    simple = [{ id: "f1", label: "Charger returned", required: true, done: false }];
    await openTab();
    await userEvent.click(await screen.findByRole("checkbox", { name: /Charger returned/ }));
    expect(sent[0]).toMatchObject({ body: { done: true } });
    expect(sent[0].url).toContain("/orders/o1/checklist/f1");
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Charger returned/ })).toBeChecked());
  });

  it("works for a role that has only the fill-in right", async () => {
    denied.codes = new Set(["can_edit_tickets", "can_create_checklist", "can_delete_checklist"]);
    await openTab();
    expect(await screen.findByRole("button", { name: "Pass, change Screen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
  });

  const noControls = () => {
    expect(screen.queryByRole("button", { name: /^Pass/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Part used" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Charger returned/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Attach")).not.toBeInTheDocument();
  };

  it("hides the controls without the fill-in right and keeps the answers", async () => {
    denied.codes = new Set(["can_edit_checklist"]);
    simple = [{ id: "f1", label: "Charger returned", required: true, done: true }];
    await openTab();
    expect(await screen.findByText("Pass")).toBeInTheDocument();
    expect(await screen.findByText("Charger returned")).toBeInTheDocument();
    noControls();
  });

  it.each([["done", /This job is closed/, ["can_edit_closed_ticket"]], ["frozen", /This status locks the job/, []]])(
    "is read only on a %s job and says why", async (key, why, codes) => {
      status = key; denied.codes = new Set(codes);
      await openTab();
      expect(await screen.findByText(why)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
      noControls();
    });

  describe("two people on one job, and saves that fail", () => {
    const gate = () => { let open = () => {}; hold = new Promise<void>((ok) => { open = () => { hold = null; ok(); }; }); return () => open(); };
    const battery = (more = {}) => ({ id: "i1", label: "Battery health", field_kind: "text", value: null, done: false, ...more });
    const box = () => screen.getByLabelText("Battery health");
    const theirs = (id: string, value: unknown) => { items = items.map((x) => (x.id === id ? { ...x, value, done: true, done_by_name: "Sam Lee" } : x)); };

    it("shows a colleague's answers after a save, and leaves the box being typed in alone", async () => {
      items = [{ id: "i1", label: "Screen", field_kind: "yes_no", done: false }, { id: "i2", label: "Battery health", field_kind: "text", done: false },
        { id: "i3", label: "Speakers", field_kind: "check_result", done: false }];
      await openTab();
      const release = gate();
      await userEvent.click(button("Yes"));
      await userEvent.type(box(), "87");
      theirs("i3", "fail");
      release();
      expect(await screen.findByRole("button", { name: "Fail, change Speakers" })).toBeInTheDocument();
      expect(box()).toHaveValue("87");
      expect(box()).toHaveFocus();
    });

    it("doesn't overwrite an answer given meanwhile: it shows that one and says whose it is", async () => {
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Pass, change Screen" }));
      theirs("i1", "fail");
      await userEvent.click(button("Caution"));
      expect(await screen.findByText(/Sam Lee has changed this answer/)).toBeInTheDocument();
      expect(items[0].value).toBe("fail");
      await ok();
      expect(await screen.findByRole("button", { name: "Fail, change Screen" })).toBeInTheDocument();
    });

    it("gives back the words that lost to a colleague's answer", async () => {
      items = [battery()];
      await openTab();
      await userEvent.type(box(), "87%");
      theirs("i1", "90%");
      await userEvent.keyboard("{Enter}");
      expect(await screen.findByText(/You typed: “87%”/)).toBeInTheDocument();
      await ok();
      expect(await screen.findByRole("button", { name: "90%, change Battery health" })).toBeInTheDocument();
    });

    it("keeps showing the saved picks after a refused press, so the next one doesn't wipe them", async () => {
      items = [{ id: "i1", label: "Came with", field_kind: "multiselect", options: ["Case", "Charger", "Box"], value: ["Case"], done: true }];
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Case, change Came with" }));
      const release = gate();
      refuse = true;
      await userEvent.click(button("Charger"));
      refuse = false;
      await userEvent.click(button("Box"));
      release();
      await ok();
      await waitFor(() => expect(items[0].value).toEqual(["Case", "Charger", "Box"]));
      await waitFor(() => expect(row("Came with").getByText("Done").closest("li")).not.toHaveAttribute("aria-busy"));
      for (const o of ["Case", "Charger", "Box"]) expect(button(o)).toHaveAttribute("aria-pressed", "true");
      refuse = true;
      await userEvent.click(button("Box"));
      await ok();
      await waitFor(() => expect(button("Box")).toHaveAttribute("aria-pressed", "true"));
      refuse = false;
      await userEvent.click(button("Charger"));
      await waitFor(() => expect(items[0].value).toEqual(["Case", "Box"]));
    });

    it("keeps a refused answer through a tab change, warns before closing, and saves it with Save and close", async () => {
      items = [battery()];
      refuse = true;
      await openTab();
      await userEvent.type(box(), "87%{Enter}");
      await ok();
      await userEvent.click(screen.getByRole("tab", { name: /Details/ }));
      expect(screen.queryByLabelText("Battery health")).not.toBeInTheDocument();
      await userEvent.click(screen.getByRole("tab", { name: /Checklists/ }));
      expect(await screen.findByLabelText("Battery health")).toHaveValue("87%");
      await userEvent.click(screen.getAllByRole("button", { name: /^Close/ })[0]);
      expect(await screen.findByText(/changes that aren't saved yet/)).toBeInTheDocument();
      await userEvent.click(button("Cancel"));
      refuse = false;
      await userEvent.click(button(/^Save and close/i));
      await waitFor(() => expect(items[0].value).toBe("87%"));
    });

    it("doesn't save a text answer again for its trailing space", async () => {
      items = [battery({ value: "87% ", done: true })];
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: /change Battery health/ }));
      await userEvent.click(box());
      await userEvent.tab();
      expect(await screen.findByRole("button", { name: /change Battery health/ })).toBeInTheDocument();
      expect(sent).toEqual([]);
    });

    it("ignores a second press on a simple check while the first is saving", async () => {
      simple = [{ id: "f1", label: "Charger returned", done: false }];
      await openTab();
      const tick = await screen.findByRole("checkbox", { name: /Charger returned/ }), release = gate();
      await userEvent.click(tick);
      await userEvent.click(tick);
      release();
      await waitFor(() => expect(tick).toBeChecked());
      expect(sent).toHaveLength(1);
    });

    it("calls a PDF a file, with an icon, and a picture a photo", async () => {
      items = [{ id: "i1", label: "Keyboard", field_kind: "check_result", value: "fail", done: true, file_ids: ["a", "b"], file_types: { a: "image/png", b: "application/pdf" } },
        { id: "i2", label: "Receipt", field_kind: "file", done: true, file_ids: ["c"], file_types: { c: "application/pdf" } }];
      await openTab();
      expect(await screen.findByRole("button", { name: "1 file, Receipt" })).toBeInTheDocument();
      await userEvent.click(button("2 files, Keyboard"));
      expect(button("Open file 2, Keyboard").querySelector("[data-icon=description]")).toBeInTheDocument();
      expect(button("Remove photo 1, Keyboard")).toBeInTheDocument();
    });
  });
});
