// Guards two DESIGN.md rules across every screen's source, so they can't creep back in:
//  1. No text below 12px (text-2xs is 11px; arbitrary 9–11.5px sizes).
//  2. No "AI" icons (sparkles / magic wand). They make a work tool look generated.
//  3. No purple, violet, indigo or fuchsia: off-brand (sapphire plus meaning colours only).
//  4. No decorative icon tiles: the hex tile and the generic product glyph are gone for good.
//  5. One side panel and one pop-up: a dimmed backdrop is drawn only by components/Drawer and
//     components/Dialog, so every panel has the same header, close button, widths and footer.
//  6. Hide what a role can't do, like Orderry (owner, 22 Dec): no greyed button or "Needs the …
//     right" note for a missing permission. Grey with a reason only for other blocks. The one
//     exception is the plain "no access" page for an address typed by hand (RequirePermission).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname);

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return sourceFiles(p);
    return /\.(tsx?|css)$/.test(name) && !/\.test\./.test(name) ? [p] : [];
  });
}

function offenders(pattern: RegExp, allow: string[] = []): string[] {
  const hits: string[] = [];
  for (const file of sourceFiles(SRC)) {
    if (allow.some((a) => relative(SRC, file).startsWith(a))) continue;
    readFileSync(file, "utf8").split("\n").forEach((line, i) => {
      if (pattern.test(line)) hits.push(`${relative(SRC, file)}:${i + 1}`);
    });
  }
  return hits;
}

describe("design rules", () => {
  it("has no text smaller than 12px", () => {
    expect(offenders(/\btext-2xs\b|\btext-\[(?:[0-9]|10|11)(?:\.\d+)?px\]/)).toEqual([]);
  });

  it("uses no sparkle or magic-wand icons", () => {
    expect(offenders(/\bauto_awesome\b|\bSparkles\b|\bWand2?\b/)).toEqual([]);
  });

  it("uses no purple, violet, indigo or fuchsia classes", () => {
    expect(offenders(/\b(?:purple|violet|indigo|fuchsia)-\d{2,3}\b/)).toEqual([]);
  });

  it("has no hex icon tiles or generic product glyph tiles", () => {
    expect(offenders(/\bHexTile\b|\bproductGlyph\b/)).toEqual([]);
  });

  // Full-screen views that are not a panel or a pop-up keep their own backdrop: the mobile Go app,
  // the customer's public pages, photo viewers and the camera, and the app shell (menu, search).
  it("draws a dimmed backdrop only in the shared Drawer and Dialog", () => {
    expect(offenders(/\bbg-(?:ink-primary|black|slate-900)\/\d+/, [
      "components/Drawer.tsx", "components/Dialog.tsx", "components/Shell.tsx",
      "go/", "public/", "pages/orders/PhotoAnnotator.tsx", "components/ScanButton.tsx",
    ])).toEqual([]);
  });

  it("hides what a role can't do instead of greying it with a permission note", () => {
    expect(offenders(/\bneedsPermissions?\b|\bneedsPermissionShort\b/, [
      "components/permissionText.ts", "components/RequirePermission.tsx",
    ])).toEqual([]);
  });

  // A filter that borrows the full-width text-box style and then asks for w-auto still stretches
  // across the page (w-full wins), pushing search onto its own line (owner, 22 Dec: Assets ownership).
  it("never asks a full-width input style to be auto width", () => {
    expect(offenders(/\binputCls\}\s+w-auto\b|(?<![:\w-])w-full\b[^"`]*(?<![:\w-])w-auto\b/)).toEqual([]);
  });

  // A page must end where its content ends. Settings had pb-80 (320px of blank) under every
  // section so dropdowns could open downward; TeklySelect now opens upward when there is no room
  // (owner, 22 Dec: "most of the pages under settings over scroll").
  it("shows money one way: whole amounts never get .00 (₹9,400, not ₹9,400.00)", () => {
    expect(offenders(/money\([^)]*,\s*true\)/)).toEqual([]);
    expect(offenders(/\{(?:cur|currency|currencySymbol|docCur\.symbol)\}\{[^}]*toFixed\(2\)/)).toEqual([]);
    expect(offenders(/const money = \(v: number\) => `\$\{cur\}\$\{v\.toFixed\(2\)\}`/)).toEqual([]);
  });

  it("keeps text on the type scale: bold only for the one big amount, no 13px", () => {
    expect(offenders(/^(?!.*text-[2-5]xl).*(?<![\w:-])font-bold\b/)).toEqual([]);
    expect(offenders(/text-\[13px\]/)).toEqual([]);
  });

  it("runs Settings pages, My work and Tasks full width (no narrow page column)", () => {
    const capped = offenders(/className="(?:space-y-\d+ )?max-w-(?:[3-6]xl|\[1120px\])\b/)
      .filter((f) => /^pages\/(settings|tasks)\/|^pages\/timesheets\/MyWorkHub/.test(f));
    expect(capped).toEqual([]);
  });

  it("lays the job and the new work order form out as one sheet, not boxes inside boxes", () => {
    expect(readFileSync(join(SRC, "pages/orders/CreateOrderDrawer.tsx"), "utf8")).toContain('className="flat-sheet"');
    expect(readFileSync(join(SRC, "pages/orders/WODrawer.tsx"), "utf8")).toMatch(/form-sheet[\s\S]*<SheetSection title="Job">/);   // the job's own sections, one line apart
    expect(readFileSync(join(SRC, "index.css"), "utf8")).toMatch(/\.flat-sheet > \* \+ \*/);
  });

  it("never greys a control just because the role lacks a right: it is left out instead (like Orderry)", () => {
    expect(offenders(/disabled=\{[^}]*!can\(/)).toEqual([]);
  });

  it("adds no huge blank space under a page to scroll into", () => {
    expect(offenders(/\bpb-(?:6\d|[7-9]\d|\[\d{3}px\])\b/)).toEqual([]);
    // Settings sections sit in a pane that already ends 40px under the content; a section adding
    // its own bottom space on top of that made some pages end 80-120px below their last card.
    const extra = offenders(/className="max-w-[^"]*\bpb-\d+\b/).filter((h) => h.startsWith("pages/settings/"));
    expect(extra).toEqual([]);
  });
});
