import { describe, it, expect } from "vitest";
import { NAV, CATS, SEC_CAT, SEC_KW, searchSections, sectionLock, SETTINGS_AREA_PERMS } from "./settingsRegistry";

const catIds = new Set(CATS.map((c) => c.id));

describe("settings registry integrity", () => {
  it("has no duplicate section ids", () => {
    const ids = NAV.map((n) => n.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  // The regression guard: a section missing a category silently vanishes from the
  // grouped nav. Every section MUST be categorized into a real category.
  it("every section is in a real category", () => {
    for (const n of NAV) {
      expect(SEC_CAT[n.id], `${n.id} has no category`).toBeDefined();
      expect(catIds.has(SEC_CAT[n.id]), `${n.id} → unknown category ${SEC_CAT[n.id]}`).toBe(true);
    }
  });

  it("every section has search keywords", () => {
    for (const n of NAV) {
      expect(SEC_KW[n.id], `${n.id} has no keywords`).toBeTruthy();
    }
  });

  it("every category contains at least one section (no empty groups)", () => {
    for (const c of CATS) {
      expect(NAV.some((n) => SEC_CAT[n.id] === c.id), `category ${c.id} is empty`).toBe(true);
    }
  });
});

describe("searchSections", () => {
  it("returns nothing for an empty query", () => {
    expect(searchSections("")).toEqual([]);
    expect(searchSections("   ")).toEqual([]);
  });

  it.each([
    ["invoice number", "finance"],
    ["reminder", "notifications"],
    ["add tech", "team"],
    ["tax", "pricing"],
    ["vin", "industry"],
    ["warehouse", "warehouses"],
    ["sso", "sso"],
    ["what you repair", "industry"],
    ["currencies", "finance"],
    ["rounding", "finance"],
    ["clock in", "team"],
    ["two-step", "team"],
    ["timer", "jobs"],
    ["comments", "jobs"],
    ["part arrived", "jobs"],
    ["duplicate", "general"],
  ])("search %j surfaces the %s section", (q, expectedId) => {
    const hits = searchSections(q).map((h) => h.id);
    expect(hits).toContain(expectedId);
  });

  it("is case-insensitive and matches labels too", () => {
    expect(searchSections("APPROVALS").map((h) => h.id)).toContain("approvals");
  });

  it("returns [] for gibberish", () => {
    expect(searchSections("zzzznotathing")).toEqual([]);
  });
});

describe("integrations that aren't real yet stay hidden", () => {
  it("E-commerce isn't in the nav or search without the beta flag", () => {
    expect(NAV.some((n) => n.id === "ecommerce")).toBe(false);
    expect(searchSections("shopify")).toEqual([]);
  });
});

// PR 316 review: each section needs its own permission; a section the role can't use is greyed
// with the reason, never hidden.
describe("settings section permissions", () => {
  const only = (code: string) => (c?: string) => !c || c === code;
  it("checklist templates alone opens Checklists, and nothing else", () => {
    const can = only("can_manage_checklist_templates");
    expect(sectionLock("checklists", can)).toBeNull();
    expect(sectionLock("general", can)).toBe("Needs the \u201cManage company settings\u201d permission. Ask the owner to add it to your role.");
  });
  it("Team opens for employees, roles or payroll; its reason names them", () => {
    expect(sectionLock("team", only("can_manage_roles"))).toBeNull();
    expect(sectionLock("team", only("can_manage_employees"))).toBeNull();
    // its sign-in and time clock tab holds company settings, so that right opens it too
    expect(sectionLock("team", only("can_manage_settings"))).toBeNull();
    expect(sectionLock("team", only("can_manage_terminals"))).toBe("Needs the \u201cManage employees\u201d, \u201cManage roles and permissions\u201d, \u201cManage payroll runs and schedules\u201d or \u201cManage company settings\u201d permission. Ask the owner to add it to your role.");
  });
  it("card readers alone opens Integrations", () => {
    expect(sectionLock("integrations", only("can_manage_terminals"))).toBeNull();
  });
  it("company settings still opens every other section", () => {
    const can = only("can_manage_settings");
    for (const n of NAV) if (!["checklists", "memberships"].includes(n.id)) expect(sectionLock(n.id, can), n.id).toBeNull();
  });
  it("the area list has every code a section uses", () => {
    for (const code of ["can_manage_settings", "can_manage_checklist_templates", "can_manage_employees", "can_manage_roles", "can_manage_terminals", "can_manage_membership_plans"])
      expect(SETTINGS_AREA_PERMS).toContain(code);
  });
});
