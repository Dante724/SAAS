// Owner rule: a greyed button is neutral grey whatever its variant. A greyed Delete never stays
// pink and a greyed primary never turns pale blue (a 50% fade of its colour did both).
import { describe, it, expect } from "vitest";
import { buttonClass, type ButtonVariant } from "./Button";

describe("buttonClass disabled look", () => {
  it.each<ButtonVariant>(["primary", "secondary", "danger", "dangerSolid", "success"])("%s greys out instead of fading its colour", (v) => {
    const c = buttonClass(v);
    expect(c).toContain("disabled:text-ink-placeholder");
    expect(c).toMatch(/disabled:bg-slate-(50|100)/);
    expect(c).not.toContain("disabled:opacity");
  });
});
