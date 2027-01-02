import { describe, expect, it } from "vitest";
import { fitOf } from "../components/ProductPicture";
import { symbolOf, tintOf } from "./productSymbol";

const PRODUCTS: [string, string, string?][] = [
  ["iPhone 13 Battery", "battery"], ["iPhone 13 Screen", "screen"], ["iPad Screen", "screen"], ["Laptop Display 14 inch", "screen"],
  ["Laptop Battery 56Wh", "battery"], ["MacBook Keyboard", "keyboard"], ["Phone Case", "case"], ["Power Bank 10000", "powerbank"],
  ["Power IC Kit", "chip"], ["SSD 512 GB", "memory"], ["Tempered Glass", "glass"], ["Thermal Paste", "paste"], ["USB-C Charger 30W", "charger"],
  ["USB-C Flex Cable", "cable"], ["Wireless Earbuds", "earbuds"], ["iPhone Charging Port", "port"],
  // the last part named is the thing itself, and "for" and "with" only add to it
  ["Charging Port Flex Cable", "cable"], ["Laptop Battery Charger", "charger"], ["Screen Protector iPhone 14", "glass"], ["Camera lens protector", "glass"],
  ["Case with screen protector", "case"], ["Keyboard case for iPad", "case"], ["Charger (with cable)", "charger"], ["Phone stand", "product"], ["Laptop bag", "product"],
  ["Stand for iPhone 13", "product"], ["Kit for battery replacement", "battery"],
  // devices, also with what is in them
  ["iPhone 13 128 GB", "phone"], ["Dell Laptop i5 8GB RAM 256 GB SSD", "laptop"], ["Laptop SSD 1 TB", "memory"], ["Galaxy Watch 6", "watch"], ["Galaxy Tab S9", "tablet"],
  ["Galaxy S23", "phone"], ["Nintendo Switch", "console"], ["Xbox Controller", "controller"], ["E-Bike", "bicycle"], ["Car charger", "charger"], ["Car tyre 205/55", "tyre"],
  // whole words only
  ["Showcase lamp", "product"], ["Topical cream", "product"], ["Carpet", "product"], ["Import fee", "product"], ["Simple thing", "product"],
  // plurals and other languages
  ["Batteries AA", "battery"], ["Cables", "cable"], ["M2 screws", "screws"], ["Batería de iPhone 13", "battery"], ["Écran iPhone", "screen"], ["Protector de pantalla", "glass"],
  ["Funda para iPhone", "case"], ["Ladegerät 30W", "charger"], ["Schutzhülle für Handy", "case"], ["Cabo USB", "cable"], ["iPhone की बैटरी", "battery"], ["लैपटॉप स्क्रीन", "screen"],
  // the name says nothing: the category, then the plain box
  ["A2482 OEM", "battery", "Batteries"], ["A2482 OEM", "product", "Accessories"], ["iPhone 13 Battery", "battery", "Screens"], ["", "product"],
];
const SERVICES: [string, string, string?][] = [
  ["Screen replacement labour", "screen"], ["Battery replacement labour", "battery"], ["Diagnostics fee", "diagnostics"], ["Water damage treatment", "water"],
  ["Software reinstall / setup", "software"], ["Data recovery", "recovery"], ["Hard drive data recovery", "recovery"], ["Express service surcharge", "service"],
  ["Charging port repair", "port"], ["Motherboard repair", "chip"], ["Keyboard replacement labour", "keyboard"], ["Repair, one hour", "labor"], ["Bench labor", "labor"],
  ["Phone repair", "phone"], ["Pickup", "service"],
];

describe("the symbol of a product or service", () => {
  it.each(PRODUCTS)("product %s is a %s %s", (name, want, category) => expect(symbolOf({ name, category, kind: "product" })).toBe(want));
  it.each(SERVICES)("service %s is a %s %s", (name, want, category) => expect(symbolOf({ name, category, kind: "service" })).toBe(want));
});

describe("the color of a group", () => {
  it("is the same for everything in the group, and for a group by any name of it", () => {
    expect(tintOf({ name: "iPhone 13 Battery", category: "Batteries" })).toBe(tintOf({ name: "Something else", category: " batteries " }));
    expect(tintOf({ category: "Accessories" })).toBe(tintOf({ category: "accessories" }));
  });
  it("is plain without a group", () => expect(tintOf({ name: "iPhone 13 Battery" })).toBe("slate"));
});

describe("how a photo sits in its field", () => {
  const TILE: [number, number] = [154, 84], CARD: [number, number] = [220, 220];
  it.each([
    ["a square one is shown whole in a tile and fills the card", [800, 800], "sides", "fill"],
    ["a tall one is shown whole in a tile", [600, 800], "sides", "fill"], ["a very tall one is whole in both", [400, 800], "sides", "sides"],
    ["a landscape one fills both", [800, 600], "fill", "fill"], ["a panorama is whole in both", [1600, 400], "ends", "ends"], ["one that can't be measured fills", [0, 0], "fill", "fill"],
  ] as [string, [number, number], string, string][])("%s", (_, photo, tile, card) => { expect(fitOf(photo, TILE)).toBe(tile); expect(fitOf(photo, CARD)).toBe(card); });
});
