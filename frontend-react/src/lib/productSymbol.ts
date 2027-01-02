// Which drawn symbol a product or service gets, from the words in its name, then its category.
//  - a part wins over the device it is for: "iPhone 13 Battery" is a battery
//  - the last part named is the thing itself: "Charging Port Flex Cable" is a cable
//  - what comes after "for" or "with" only counts when nothing before it does: "Case with screen protector"
// Whole words only, without accents: English, and the plain words in Spanish, French, German, Portuguese, Hindi.
import type { SymbolName } from "../components/productSymbols";

type Words = [SymbolName, string][];
const PARTS: Words = [
  ["glass", "glass, tempered glass, screen protector, screen protectors, screen guard, glass protector, lens protector, privacy glass, protector, protector de pantalla, vidrio, vidrio templado, verre trempe, panzerglas, schutzglas, pelicula, कांच"],
  ["screen", "screen, display, lcd, oled, amoled, digitizer, touchscreen, touch screen, pantalla, ecran, bildschirm, tela, स्क्रीन, डिस्प्ले"],
  ["battery", "battery, batteries, accumulator, bateria, baterias, batterie, akku, pila, बैटरी"],
  ["powerbank", "power bank, powerbank, external battery, portable charger"],
  ["port", "port, charging port, charge port, charging dock, dock connector, connector, socket, conector, conector de carga, puerto, prise, buchse, ladebuchse, पोर्ट"],
  ["cable", "cable, charging cable, flex cable, flex, lead, wire, cord, hdmi adapter, hdmi, cabo, kabel, ladekabel, केबल, तार"],
  ["charger", "charger, adapter, adaptor, power adapter, power supply, wall plug, cargador, chargeur, ladegerat, netzteil, carregador, चार्जर"],
  ["case", "case, phone case, cover, back cover, sleeve, bumper case, funda, carcasa, coque, etui, hulle, schutzhulle, capa, capinha, कवर"],
  ["earbuds", "earbud, earbuds, airpods, buds, galaxy buds"],
  ["headphones", "headphone, headphones, headset, earphone, earphones, auriculares, casque, ecouteurs, kopfhorer, fone, fones, हेडफोन, ईयरफोन"],
  ["speaker", "speaker, loudspeaker, earpiece, buzzer, soundbar, altavoz, parlante, haut parleur, lautsprecher, alto falante, स्पीकर"],
  ["camera", "camera, webcam, lens, dashcam, camara, appareil photo, kamera, कैमरा"],
  ["keyboard", "keyboard, keypad, teclado, clavier, tastatur, कीबोर्ड"],
  ["mouse", "mouse, trackpad, touchpad, raton, souris, maus, माउस"],
  ["memory", "ssd, hdd, nvme, hard drive, hard disk, memory, memory card, sd card, microsd, ram, flash drive, usb drive, usb stick, pen drive, pendrive, storage, disco duro, memoria, disque dur, festplatte, speicher, मेमोरी"],
  ["chip", "chip, ic, cpu, gpu, processor, motherboard, mainboard, logic board, board, graphics card, placa, placa base, carte mere, platine, hauptplatine, मदरबोर्ड"],
  ["sim", "sim, sim card, sim tray, esim"],
  ["controller", "controller, gamepad, joystick, joy con, joycon, mando, manette"],
  ["paste", "paste, thermal paste, glue, adhesive, tape, flux, solder paste, grease, sealant, pasta, pasta termica, pegamento, colle, kleber, warmeleitpaste, cola, गोंद"],
  ["screws", "screw, bolt, nut, washer, tornillo, vis, schraube, parafuso, पेंच"],
  ["tool", "tool, toolkit, tool kit, repair kit, screwdriver, tweezers, spudger, soldering iron, wrench, plier, pliers, herramienta, outil, werkzeug, schraubendreher, ferramenta, औज़ार"],
  ["tyre", "tyre, tire, inner tube, wheel, rim, llanta, neumatico, pneu, reifen, टायर"],
  ["carpart", "brake, brake pad, brake disc, oil filter, air filter, spark plug, wiper, headlight, clutch, alternator, freno, frein, bremse, freio"],
  ["diagnostics", "diagnostic, diagnostics, diagnosis, inspection, assessment, checkup, diagnostico, diagnose"],
  ["recovery", "data recovery, data transfer, data backup, backup, recuperacion de datos, recuperation de donnees, datenrettung"],
  ["water", "water damage, liquid damage, water damage treatment, ultrasonic cleaning, dano por agua, wasserschaden"],
  ["software", "software, operating system, os install, virus removal, firmware, windows install, antivirus"],
  // accessories without a symbol of their own: the box, not the device they are for
  ["product", "stand, holder, mount, bag, backpack, stylus, pencil, hinge, button, bracket, frame, housing, fan, strap, band, pad, mat, light"],
];
const DEVICES: Words = [
  ["phone", "phone, smartphone, mobile, handset, cellphone, iphone, galaxy, pixel, oneplus, redmi, xiaomi, huawei, telefono, movil, celular, telephone, handy, फोन, मोबाइल"],
  ["tablet", "tablet, ipad, galaxy tab, tab, tableta, टैबलेट"],
  ["laptop", "laptop, notebook, macbook, chromebook, thinkpad, portatil, ordinateur portable, लैपटॉप"],
  ["desktop", "desktop, computer, pc, imac, mac mini, monitor, tv, television, ordenador, ordinateur, कंप्यूटर"],
  ["watch", "watch, smartwatch, apple watch, galaxy watch, reloj, montre, uhr, relogio, घड़ी"],
  ["console", "console, playstation, ps4, ps5, xbox, nintendo, nintendo switch, steam deck, consola, konsole"],
  ["bicycle", "bicycle, bike, ebike, cycle, bicicleta, velo, fahrrad, साइकिल"],
  ["car", "car, vehicle, auto, coche, carro, voiture, fahrzeug, कार"],
];
const WORK: Words = [["labor", "labor, labour, repair, replacement, installation, install, fitting, service hour, hour, mano de obra, reparacion, main d oeuvre, reparation, reparatur, mao de obra, reparo, मरम्मत"]];
const TURNS = new Set(["for", "with", "w", "para", "pour", "fur", "con", "avec", "mit", "com", "de", "du", "von", "plus"]);

const words = (s: string) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC").replace(/[+(]/g, " plus ").match(/[\p{L}\p{M}\p{N}]+/gu) || [];
const dictionary = (list: Words) => new Map(list.flatMap(([symbol, all]) => all.split(", ").map((w) => [words(w).join(" "), symbol] as const)));
const PART = dictionary(PARTS), DEVICE = dictionary(DEVICES), JOB = dictionary(WORK);
const LONGEST = 4;

/** The last thing of this list that the words name; of two that end together, the longer one. */
function lastNamed(list: Map<string, SymbolName>, w: string[]): SymbolName | undefined {
  for (let end = w.length; end > 0; end--) {
    for (let n = Math.min(LONGEST, end); n > 0; n--) {
      const said = w.slice(end - n, end).join(" ");
      const hit = list.get(said) || (said.length > 3 && said.endsWith("s") ? list.get(said.slice(0, -1)) : undefined);
      if (hit) return hit;
    }
  }
}

function named(text: string, service: boolean): SymbolName | undefined {
  let all = words(text);
  // "Laptop i5 8GB RAM 256GB SSD" is a laptop: memory with a size before it only describes the device
  if (lastNamed(DEVICE, all)) all = words(all.join(" ").replace(/\b\d+ ?[gt]b (?:ram|ssd|hdd|nvme|storage|memory)\b/g, " "));
  const turn = all.findIndex((x, i) => i > 0 && TURNS.has(x));
  const head = turn < 0 ? all : all.slice(0, turn), rest = turn < 0 ? [] : all.slice(turn);
  // phrases such as "protector de pantalla" hold one of the turning words themselves
  const phrase = turn < 0 ? undefined : [4, 3, 2].map((n) => PART.get(all.slice(0, n).join(" "))).find(Boolean);
  return phrase || lastNamed(PART, head) || lastNamed(DEVICE, head) || lastNamed(PART, rest) || (service ? lastNamed(JOB, all) : undefined);
}

export type Pictured = { name?: string | null; category?: string | null; kind?: "product" | "service" };
const known = new Map<string, SymbolName>();

export function symbolOf({ name, category, kind }: Pictured): SymbolName {
  const service = kind === "service", key = `${kind}|${name}|${category}`;
  let s = known.get(key);
  if (!s) {
    if (known.size > 2000) known.clear();
    s = named(name || "", service) || named(category || "", service) || (service ? "service" : "product");
    known.set(key, s);
  }
  return s;
}

/** The soft colors a group of products can have. Red and amber are kept for warnings. */
export const TINTS = ["blue", "sky", "teal", "green", "moss", "slate"] as const;
export type Tint = (typeof TINTS)[number];
const TINT_OF: Partial<Record<SymbolName, Tint>> = {
  screen: "blue", glass: "sky", battery: "green", powerbank: "green", cable: "teal", charger: "teal", port: "sky", chip: "slate", memory: "slate",
  case: "moss", tool: "slate", screws: "slate", paste: "moss", phone: "blue", tablet: "blue", laptop: "sky", headphones: "teal", earbuds: "teal",
};
/** One group, one color, always the same: by what the group's name says, else by the name's letters. */
export function tintOf({ category, kind }: Pictured): Tint {
  if (kind === "service") return "blue";
  const group = (category || "").trim();
  if (!group) return "slate";
  if (/accessor|accesor|zubeh|acess/i.test(group)) return "moss";
  const s = named(group, false);
  if (s && TINT_OF[s]) return TINT_OF[s]!;
  let n = 0;
  for (const c of group.toLowerCase()) n = (n * 31 + c.codePointAt(0)!) >>> 0;
  return TINTS[n % (TINTS.length - 1)];
}
