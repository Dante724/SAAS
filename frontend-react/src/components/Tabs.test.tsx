// Polish: a tab row too long for its space scrolls sideways (no scrollbar), so it fades out at the
// edge that has more tabs past it. Without the fade a cut-off last tab ("Communications" in the
// client drawer at 1440px) just looked clipped.
import { describe, it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import Tabs from "./Tabs";

const TABS = ["General info", "Devices", "Work orders", "Purchases", "Loyalty", "Communications"].map((l, i) => ({ id: String(i), label: l }));
const size = (el: HTMLElement, scrollWidth: number, clientWidth: number, scrollLeft = 0) => {
  Object.defineProperty(el, "scrollWidth", { configurable: true, value: scrollWidth });
  Object.defineProperty(el, "clientWidth", { configurable: true, value: clientWidth });
  el.scrollLeft = scrollLeft;
};
const row = () => render(<Tabs label="Sections" value="0" onChange={() => {}} tabs={TABS} />);

describe("Tabs overflow fade", () => {
  it("no fade when every tab fits", () => {
    row();
    const list = screen.getByRole("tablist");
    size(list, 600, 600);
    fireEvent.scroll(list);
    expect(list.dataset.fade).toBe("none");
  });

  it("fades the far edge when more tabs sit past it, and the near edge once scrolled", () => {
    row();
    const list = screen.getByRole("tablist");
    size(list, 700, 600, 0);
    fireEvent.scroll(list);
    expect(list.dataset.fade).toBe("end");
    expect(list.style.maskImage || list.style.webkitMaskImage).toMatch(/gradient/);
    size(list, 700, 600, 50);
    fireEvent.scroll(list);
    expect(list.dataset.fade).toBe("both");
    size(list, 700, 600, 100);
    fireEvent.scroll(list);
    expect(list.dataset.fade).toBe("start");
  });
});
