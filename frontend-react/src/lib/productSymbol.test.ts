import { describe, expect, it } from "vitest";
import { fitOf } from "../components/ProductPicture";
import { shopTrade, symbolOf, tintOf } from "./productSymbol";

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
  ["Galaxy S23", "phone"], ["Nintendo Switch", "console"], ["Xbox Controller", "controller"], ["E-Bike", "ebike"], ["Quad core PC", "desktop"], ["Set of four cables", "cable"], ["Long range antenna", "product"], ["Rock salt", "product"], ["Work boots", "product"], ["Car charger", "charger"], ["Car tyre 205/55", "tyre"],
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

// real names of each trade: [name, symbol]; the shop's own trade is given
const TRADES: [string, string, [string, string][]][] = [
  ["computer", "computers", [["HP LaserJet printer", "printer"], ["Dell 24 monitor", "monitor"], ["iMac 27", "allinone"], ["HP All-in-One 22", "allinone"], ["Gaming PC tower", "desktop"], ["Printer power cable", "cable"], ["Monitor stand", "product"], ["Desktop power supply 550W", "charger"],
    ["Laptop fan", "product"], ["Logitech wireless mouse", "mouse"], ["ThinkPad keyboard", "keyboard"], ["Crucial 16GB RAM", "memory"], ["ASUS motherboard B550", "chip"], ["HDMI cable 2m", "cable"], ["Webcam 1080p", "camera"]]],
  ["tools", "tools", [["DeWalt cordless drill 20V", "drill"], ["Makita 18V battery", "toolbattery"], ["Milwaukee M18 charger", "charger"], ["Circular saw blade 190mm", "blade"], ["Bosch angle grinder", "grinder"], ["SDS drill bit 8mm", "drillbit"], ["Claw hammer", "hammer"], ["Air compressor 50L", "compressor"],
    ["Battery", "toolbattery"], ["Hand saw", "saw"], ["Jigsaw blades", "blade"], ["Torque wrench", "labor"], ["Cutting disc 125mm", "blade"], ["Carbon brushes for Makita grinder", "grinder"], ["Taladro inalámbrico", "drill"], ["Sägeblatt 210mm", "blade"]]],
  ["small_engine", "small engine", [["Stihl MS170 chain", "sawchain"], ["Chain", "sawchain"], ["Oregon guide bar 16 inch", "sawchain"], ["Honda lawn mower blade", "blade"], ["NGK spark plug BPMR7A", "sparkplug"], ["Briggs & Stratton carburetor", "carburetor"], ["Air filter for Honda GX160", "airfilter"], ["Oil filter Kohler", "oilfilter"],
    ["Toro deck belt", "belt"], ["SAE 30 engine oil", "oil"], ["5L fuel can", "fuelcan"], ["Recoil starter assembly", "starter"], ["Generac generator", "generator"], ["Pressure washer hose", "hose"], ["Snow blower belt", "belt"], ["Husqvarna chainsaw", "chainsaw"], ["Mower battery", "carbattery"], ["Zündkerze", "sparkplug"], ["Tondeuse Honda", "mower"]]],
  ["powersports", "powersports", [["Polaris ATV battery", "carbattery"], ["Yamaha drive belt", "belt"], ["Snowmobile track 137", "track"], ["Full face helmet", "helmet"], ["ATV tire 25x8-12", "tyre"], ["Sea-Doo wear ring", "oring"], ["Dirt bike chain", "chain"], ["Jet ski impeller", "propeller"], ["UTV windshield wiper", "wiper"],
    ["Can-Am oil filter", "oilfilter"], ["KTM dirt bike", "dirtbike"], ["Brake pads front", "brake"], ["Ski-Doo spark plugs", "sparkplug"], ["Quad bike", "atv"], ["Side-by-side", "utv"]]],
  ["auto", "cars", [["Battery", "carbattery"], ["Bosch wiper blades 24", "wiper"], ["Front brake pads Toyota", "brake"], ["Brake disc", "brake"], ["Alternator 120A", "alternator"], ["Headlight bulb H7", "headlight"], ["Muffler clamp", "exhaust"], ["Shock absorber rear", "shock"], ["Coolant 5L", "coolant"], ["Radiator hose", "hose"],
    ["Michelin tires 205/55R16", "tyre"], ["5W-30 motor oil", "oil"], ["Cabin air filter", "airfilter"], ["Timing belt kit", "belt"], ["Spark plugs set of 4", "sparkplug"], ["Key fob battery CR2032", "coincell"], ["Pastillas de freno", "brake"], ["Scheibenwischer", "wiper"], ["Ford F-150 truck", "truck"]]],
  ["fleet_truck", "fleet", [["Tractor", "semi"], ["Freightliner air filter", "airfilter"], ["Trailer tire", "tyre"], ["Reefer unit belt", "belt"], ["Truck battery", "carbattery"], ["Bus door seal", "seal"], ["Brake lining", "brake"], ["Trailer tail light", "headlight"], ["Diesel fuel filter", "oilfilter"], ["Semi truck", "semi"],
    ["Cargo van", "van"], ["School bus", "bus"], ["Thermo King reefer", "reefer"], ["Air brake hose", "hose"], ["DEF fluid pump", "pump"]]],
  ["bike", "bikes", [["Shimano chain", "chain"], ["KMC X11 chain", "chain"], ["Schwalbe tire 700x28", "bikewheel"], ["Inner tube 26 inch", "innertube"], ["Brooks saddle", "saddle"], ["Flat pedals", "pedal"], ["Drop handlebar", "handlebar"], ["Bike helmet", "helmet"], ["Disc brake pads", "brake"], ["Bosch e-bike battery", "battery"], ["Trek mountain bike", "bicycle"],
    ["E-bike", "ebike"], ["Cassette 11-speed", "chain"], ["Wheel truing", "bikewheel"], ["Vespa scooter", "scooter"], ["Cadena Shimano", "chain"], ["Fahrradschlauch 28", "innertube"], ["Bike light front", "headlight"]]],
  ["marine", "marine", [["Mercury 9.9 propeller", "propeller"], ["Mercury 9.9", "product"], ["Yamaha outboard motor", "outboard"], ["Bilge pump 500 GPH", "pump"], ["Marine battery group 24", "carbattery"], ["Battery", "carbattery"], ["Galvanized anchor 10 lb", "anchor"], ["Anchor chain", "chain"], ["Dock line 15 ft", "rope"], ["Life jacket adult", "lifejacket"],
    ["Impeller kit", "propeller"], ["Lower unit gear lube", "oil"], ["Boat trailer", "trailer"], ["Boat cover", "product"], ["Fuel line", "hose"], ["Trolling motor", "outboard"], ["Ancre galvanisée", "anchor"]]],
  ["general:Fridge parts,Washing machine parts,Oven parts", "appliances", [["Samsung fridge door seal", "seal"], ["Seal", "seal"], ["Samsung washer", "washer"], ["Washing machine drain pump", "pump"], ["Dryer heating element", "element"], ["Oven thermostat", "thermostat"], ["Whirlpool refrigerator", "fridge"], ["Dishwasher spray arm", "dishwasher"], ["Washer inlet hose", "hose"],
    ["Dyson vacuum cleaner", "vacuum"], ["Vacuum cleaner belt", "belt"], ["Microwave door switch", "microwave"], ["Split AC remote", "aircon"], ["Drum motor", "motor"], ["Chest freezer", "freezer"], ["Lavadora Samsung", "washer"], ["Kühlschrank Dichtung", "seal"], ["Lint filter", "airfilter"]]],
  ["general:Alterations,Sewing supplies", "tailoring", [["Zip for jacket", "zip"], ["YKK zipper 20cm", "zip"], ["Button", "button"], ["Buttons, set of 10", "button"], ["Gutermann thread black", "needle"], ["Singer sewing machine", "sewing"], ["Sewing machine needles", "needle"], ["Cotton fabric per meter", "fabric"], ["Fabric scissors", "scissors"], ["White shirt", "shirt"],
    ["Wedding dress", "dress"], ["Jeans", "trousers"], ["Suit jacket", "jacket"], ["Lining", "fabric"], ["Cremallera", "zip"], ["Reißverschluss", "zip"], ["Bobbin", "needle"]]],
  ["general:Watches,Clocks", "watches", [["Seiko strap 20mm", "strap"], ["Strap", "strap"], ["Battery", "coincell"], ["Crown", "crown"], ["Casio watch", "wristwatch"], ["Glass", "watchglass"], ["Sapphire crystal", "watchglass"], ["ETA 2824 movement", "movement"], ["Omega bracelet", "strap"], ["SR626SW", "coincell"], ["Wall clock", "clock"],
    ["Watch battery", "coincell"], ["Mainspring", "movement"], ["NATO strap", "strap"], ["Correa de reloj", "strap"], ["Pocket watch", "wristwatch"]]],
  ["general:Jewelry,Rings", "jewelry", [["Chain", "necklace"], ["Gold chain 18k", "necklace"], ["Silver ring", "jewelring"], ["Engagement ring", "jewelring"], ["Diamond 0.5ct", "stone"], ["Pearl earrings", "earrings"], ["Charm bracelet", "bracelet"], ["Pandora charm bracelet", "bracelet"], ["Pendant heart", "necklace"], ["Wedding band", "jewelring"],
    ["Ruby stone", "stone"], ["Jewelry cleaner", "cleaning"], ["Ear studs", "earrings"], ["Anillo de oro", "jewelring"], ["Collier argent", "necklace"], ["सोने की अंगूठी", "jewelring"]]],
];
const TRADE_WORK: [string, string, string][] = [["small_engine", "Chain sharpening", "sharpening"], ["small_engine", "Mower blade sharpening", "sharpening"], ["small_engine", "Carburetor cleaning", "cleaning"], ["auto", "Oil change", "oil"], ["auto", "Tire change", "tyre"], ["bike", "Bike tune-up", "tuneup"], ["bike", "Puncture repair", "tyre"],
  ["marine", "Outboard service", "outboard"], ["general", "Call-out fee", "callout"], ["general", "Washing machine installation", "washer"], ["general", "Fridge repair", "fridge"], ["general", "Hem trousers", "hem"], ["general", "Dress alteration", "alteration"], ["general", "Ring resizing", "resizing"], ["general", "Ring engraving", "engraving"],
  ["general", "Watch battery replacement", "coincell"], ["general", "Jewelry polishing", "polishing"], ["general", "Zip replacement", "zip"]];
const trade = (shop: string) => shopTrade(shop.split(":")[0], (shop.split(":")[1] || "").split(",").filter(Boolean));

describe("the symbols of each trade", () => {
  for (const [shop, label, all] of TRADES) it.each(all)(`${label}: %s is a %s`, (name, want) => expect(symbolOf({ name, kind: "product" }, trade(shop))).toBe(want));
  it.each(TRADE_WORK)("work, %s: %s is %s", (shop, name, want) => expect(symbolOf({ name, kind: "service" }, trade(shop))).toBe(want));
  // the same names in a shop that picked the template itself, before it has any category
  for (const [label, template] of Object.entries({ appliances: "appliance", tailoring: "tailoring", watches: "watches", jewelry: "jeweler" })) {
    it.each(TRADES.find(([, l]) => l === label)![2])(`${template} template: %s is a %s`, (name, want) => expect(symbolOf({ name, kind: "product" }, trade(template))).toBe(want));
  }
  it("goes by the category when the shop does everything", () => {
    expect(symbolOf({ name: "Chain 45cm", category: "Jewelry", kind: "product" })).toBe("necklace");
    expect(symbolOf({ name: "Seal 2 m", category: "Fridge parts", kind: "product" })).toBe("seal");
    expect(symbolOf({ name: "Battery", kind: "product" })).toBe("battery");
  });
  it("the name's own trade comes before the shop's", () => { expect(symbolOf({ name: "iPhone battery", kind: "product" }, "auto")).toBe("battery"); expect(symbolOf({ name: "Seiko strap 20mm", kind: "product" }, "jewelry")).toBe("strap"); });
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
