// Settings that left General (Dec 28): each one shows on its new page and saves only its own fields.
import { describe, it, expect, vi, afterEach } from "vitest";
import { useState, type ComponentType } from "react";
import { render, screen, within, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: null, can: () => true, loading: false }) }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async () => ({})), put: vi.fn() } }));

import JobDefaults from "./JobDefaults";
import { RoundingCard, StaffClockAndSignIn, WhatYouRepair } from "./CompanyCards";
import { TeamPage } from "./TeamSettings";

function Host({ Page, onSave, initial = {}, extra = {} }: { Page: ComponentType<any>; onSave: (p: any) => Promise<unknown>; initial?: any; extra?: any }) {
  const [co, setCo] = useState<any>(initial);
  const [saved] = useState(() => ({ current: initial }));
  return <Page co={co} setCo={setCo} saved={saved} onSave={onSave} {...extra} />;
}
const saveIn = (name: string) => within(screen.getByRole("region", { name })).getByRole("button", { name: "Save" });

afterEach(() => { cleanup(); document.body.innerHTML = ""; });

describe("settings moved out of General", () => {
  it.each([
    ["Job defaults", JobDefaults, "Job and task timer", "Job timer", { clock_wo_enabled: true, clock_labour_billing: undefined }],
    ["Job defaults", JobDefaults, "Part arrived alerts", "Waiting for parts", { part_arrived_alerts: true }],
    ["Finance", RoundingCard, "Round invoice totals", "Rounding", { rounding_enabled: true }],
    ["Team", StaffClockAndSignIn, "Clock in and out", "Time clock", { clock_attendance_enabled: true }],
    ["Team", StaffClockAndSignIn, "Two-step sign-in for everyone", "Two-step sign-in", { require_mfa: true }],
  ] as const)("%s: %s saves only its section", async (_page, Page, label, region, sent) => {
    const u = userEvent.setup();
    const onSave = vi.fn(async (_p: any) => {});
    render(<Host Page={Page as ComponentType<any>} onSave={onSave} />);
    expect(saveIn(region)).toBeDisabled();
    await u.click(screen.getByRole("switch", { name: label }));
    await u.click(saveIn(region));
    expect(onSave.mock.calls).toEqual([[sent]]);
  });

  it("new comments start private until the shop says otherwise", async () => {
    const u = userEvent.setup();
    const onSave = vi.fn(async (_p: any) => {});
    render(<Host Page={JobDefaults} onSave={onSave} />);
    const files = screen.getByRole("radiogroup", { name: "New files and photos" });
    await u.click(within(files).getByRole("radio", { name: /Shown to customer/ }));
    await u.click(saveIn("Comments and files on jobs"));
    expect(onSave).toHaveBeenCalledWith({ default_comment_visibility: "private", default_file_visibility: "public" });
  });

  it("the shop picks what starting another job does, and how many can run", async () => {
    const u = userEvent.setup();
    const onSave = vi.fn(async (_p: any) => {});
    render(<Host Page={JobDefaults} onSave={onSave} initial={{ clock_wo_enabled: true, clock_job_switch: "pause", clock_max_jobs: 2, clock_labour_billing: false }} />);
    const pick = screen.getByRole("radiogroup", { name: "When someone starts another job" });
    expect(within(pick).getByRole("radio", { name: /Pause the previous job/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByText("Most jobs at once")).toBeNull();
    await u.click(within(pick).getByRole("radio", { name: /Run several at once/ }));
    expect(screen.getByText("Most jobs at once")).toBeInTheDocument();
    await u.click(saveIn("Job timer"));
    expect(onSave).toHaveBeenCalledWith({ clock_wo_enabled: true, clock_job_switch: "several", clock_max_jobs: 2, clock_labour_billing: false });
  });

  it("hides that choice while the job timer is off", () => {
    render(<Host Page={JobDefaults} onSave={vi.fn()} initial={{ clock_wo_enabled: false }} />);
    expect(screen.queryByRole("radiogroup", { name: "When someone starts another job" })).toBeNull();
  });

  it("the trade is picked on Industry & assets", async () => {
    const u = userEvent.setup();
    const onSave = vi.fn(async (_p: any) => {});
    render(<Host Page={WhatYouRepair} onSave={onSave} initial={{ industry_template: "auto" }}
      extra={{ industries: [["auto", "Auto repair — Vehicles (VIN)"], ["marine", "Marine — Vessels (HIN)"]] }} />);
    expect(screen.getByRole("button", { name: /Auto repair/ })).toHaveAttribute("aria-pressed", "true");
    await u.click(screen.getByRole("button", { name: /Marine/ }));
    await u.click(saveIn("What you repair"));
    expect(onSave).toHaveBeenCalledWith({ industry_template: "marine" });
  });
});

describe("Team & roles shows each part to the roles that can use it", () => {
  const team = (props: any) => render(<TeamPage team={[]} roles={[]} invites={[]} rules={[]} catalog={{}} payLabel={() => ({ event: "", amount: "" })}
    onEditPerson={() => {}} onNewPerson={() => {}} onInvite={() => {}} onEditRole={() => {}} onNewRole={() => {}} onEditRule={() => {}} onNewRule={() => {}}
    onChanged={() => {}} onFlash={() => {}} {...props} />);
  it("a role with company settings alone gets only the sign-in and time clock tab", () => {
    team({ showPeople: false, signIn: <p>clock and sign-in</p> });
    expect(screen.getByText("clock and sign-in")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^People/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Sign-in/ })).toBeNull();   // one tab needs no tab bar
    expect(screen.queryByRole("button", { name: /Invite someone/ })).toBeNull();
  });
  it("a role that manages people but not company settings has no sign-in tab", () => {
    team({});
    expect(screen.getByRole("button", { name: /^People/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sign-in/ })).toBeNull();
  });
});
