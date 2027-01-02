"""Industry templates — the code-level source of truth for the per-industry
asset system.

Each template defines: a human label, the noun used for an asset (Device /
Vehicle / Vessel / …), the work-order button/label, its default asset GROUPS,
an ordered FIELD schema, and the identifier/scan rule (which is template- and
group-aware so a phone never shows VIN and a car never shows IMEI).

The org-editable data (groups, brands, models, identifier rules) is materialised
into the asset_groups / asset_brands / asset_models / asset_identifier_rules
tables by ``ensure_industry_seed``. This module is the authoritative default;
the tables let each shop extend/curate it without ever mixing templates.

Design guarantees (see the product spec):
  * directories are always scoped by (org_id, template_key) — never shared;
  * "Yamaha" under powersports, marine, small_engine and bike are distinct rows;
  * VIN never appears for phones; IMEI never for cars; HIN only for marine.

Phase 1 is additive: nothing here changes runtime behaviour yet. It is wired
into settings, the work-order flow and scanning in later phases.
"""
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import insert_ignore

# ── Identifier kinds ─────────────────────────────────────────────────────────
IDENTIFIER_LABELS = {
    "imei": "IMEI",
    "vin": "VIN",
    "hin": "HIN",
    "serial": "Serial number",
    "engine_serial": "Engine serial",
    "asset_tag": "Asset tag",
    "barcode": "Barcode",
}

# ── Field library ────────────────────────────────────────────────────────────
# key -> {label, type, [identifier_kind]}. Field types the frontend can render:
# text | textarea | number | bool | password | select | date | identifier.
FIELD_LIBRARY: dict[str, dict] = {
    "brand":            {"label": "Brand", "type": "text"},
    "model":            {"label": "Model", "type": "text"},
    "make":             {"label": "Make", "type": "text"},
    "year":             {"label": "Year", "type": "number"},
    "color":            {"label": "Colour", "type": "text"},
    "storage":          {"label": "Storage", "type": "text"},
    "carrier":          {"label": "Carrier", "type": "text"},
    "passcode":         {"label": "Passcode", "type": "password"},
    "password":         {"label": "Password", "type": "password"},
    "condition":        {"label": "Condition", "type": "text"},
    "cpu":              {"label": "CPU", "type": "text"},
    "ram":              {"label": "RAM", "type": "text"},
    "os":               {"label": "Operating system", "type": "text"},
    "charger_received": {"label": "Charger received", "type": "bool"},
    "voltage":          {"label": "Voltage", "type": "text"},
    "fuel_type":        {"label": "Fuel type", "type": "text"},
    "warranty_status":  {"label": "Warranty status", "type": "text"},
    "engine_model":     {"label": "Engine model", "type": "text"},
    "engine_size":      {"label": "Engine size", "type": "text"},
    "engine":           {"label": "Engine", "type": "text"},
    "transmission":     {"label": "Transmission", "type": "text"},
    "trim":             {"label": "Trim", "type": "text"},
    "hours":            {"label": "Hours", "type": "number"},
    "odometer_hours":   {"label": "Odometer / hours", "type": "number"},
    "mileage":          {"label": "Mileage", "type": "number"},
    "plate":            {"label": "Plate", "type": "text"},
    "plate_registration": {"label": "Plate / registration", "type": "text"},
    "registration":     {"label": "Registration", "type": "text"},
    "frame_size":       {"label": "Frame size", "type": "text"},
    "battery_serial":   {"label": "Battery serial", "type": "text"},
    "length":           {"label": "Length", "type": "number"},
    "unit_number":      {"label": "Unit number", "type": "text"},
    "dot_number":       {"label": "DOT number", "type": "text"},
    "gvwr":             {"label": "GVWR", "type": "text"},
    # appliances, garments, watches and jewelry (each only on its own template's item form)
    "power_source":     {"label": "Power", "type": "select", "options": ["Electric", "Gas"]},
    "purchase_date":    {"label": "Purchase date", "type": "date"},
    "fabric":           {"label": "Fabric", "type": "text", "example": "Wool"},
    "garment_size":     {"label": "Size", "type": "text", "example": "40R"},
    "marks":            {"label": "Stains or damage", "type": "textarea", "example": "Small stain on the left cuff"},
    "chest":            {"label": "Chest", "type": "text", "section": "Measurements", "example": "40 in"},
    "shoulders":        {"label": "Shoulders", "type": "text", "section": "Measurements", "example": "18 in"},
    "waist":            {"label": "Waist", "type": "text", "section": "Measurements", "example": "34 in"},
    "hips":             {"label": "Hips", "type": "text", "section": "Measurements", "example": "41 in"},
    "inseam":           {"label": "Inseam", "type": "text", "section": "Measurements", "example": "30 in"},
    "sleeve":           {"label": "Sleeve", "type": "text", "section": "Measurements", "example": "25 1/2 in"},
    "garment_length":   {"label": "Length", "type": "text", "section": "Measurements", "example": "29 in"},
    "garment_width":    {"label": "Width", "type": "text", "section": "Measurements", "example": "54 in"},
    "reference_number": {"label": "Reference number", "type": "text", "example": "SPB143"},
    "movement":         {"label": "Movement", "type": "select", "options": ["Quartz", "Automatic", "Manual wind", "Solar"]},
    "case_material":    {"label": "Case material", "type": "text", "example": "Stainless steel"},
    "strap":            {"label": "Strap or bracelet", "type": "text", "example": "Brown leather strap"},
    "water_resistance": {"label": "Water resistance", "type": "text", "example": "100 m"},
    "metal":            {"label": "Metal", "type": "select", "options": [
        "Yellow gold", "White gold", "Rose gold", "Platinum", "Silver", "Palladium", "Titanium", "Stainless steel",
        "Gold plated", "Other"]},
    "purity":           {"label": "Purity", "type": "select", "options": [
        "24K (999)", "22K (916)", "18K (750)", "14K (585)", "10K (417)", "9K (375)", "Platinum 950", "Silver 925",
        "Not marked", "Other"]},
    "stones":           {"label": "Stones", "type": "textarea", "example": "1 round diamond 0.5 ct, 6 small sapphires"},
    "ring_size":        {"label": "Ring size", "type": "text", "example": "6 1/2"},
    "piece_length":     {"label": "Length", "type": "text", "example": "18 in"},
    "hallmark":         {"label": "Hallmark", "type": "text", "example": "750 inside the band"},
    "weight_before":    {"label": "Weight before (g)", "type": "number", "example": "4.25"},
    "weight_after":     {"label": "Weight after (g)", "type": "number", "example": "4.31"},
    "declared_value":   {"label": "Declared value", "type": "number", "example": "1500"},
    # identifier-typed fields (carry a scan kind)
    "imei":             {"label": "IMEI", "type": "identifier", "identifier_kind": "imei"},
    "serial":           {"label": "Serial number", "type": "identifier", "identifier_kind": "serial"},
    "vin":              {"label": "VIN", "type": "identifier", "identifier_kind": "vin"},
    "hin":              {"label": "HIN", "type": "identifier", "identifier_kind": "hin"},
    "engine_serial":    {"label": "Engine serial", "type": "identifier", "identifier_kind": "engine_serial"},
    "asset_tag":        {"label": "Asset tag", "type": "identifier", "identifier_kind": "asset_tag"},
    # identifier fields whose concrete kind depends on the group (resolved via
    # the group identifier rule); default label reflects the mixed case
    "serial_vin":       {"label": "Serial / VIN", "type": "identifier", "identifier_kind": "serial"},
    "vin_serial":       {"label": "VIN / Serial", "type": "identifier", "identifier_kind": "serial"},
}


def _g(key: str, label: str) -> dict:
    return {"key": key, "label": label}


# ── Templates ────────────────────────────────────────────────────────────────
# ``groups`` items may carry an optional per-group identifier override.
TEMPLATES: dict[str, dict] = {
    "mobile_phone": {
        "label": "Mobile / Phone Repair",
        "asset_label": "Device", "asset_label_plural": "Devices",
        "wo_button": "+ Ticket", "wo_title": "Create Phone Repair Ticket", "wo_noun": "ticket",
        "fields": ["brand", "model", "imei", "serial", "color", "storage", "carrier", "passcode", "condition"],
        "identifier": {"primary": "imei", "allowed": ["imei", "serial", "barcode"]},
        "groups": [
            {**_g("phone", "Phone")},
            {**_g("tablet", "Tablet"), "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]}},
            {**_g("smartwatch", "Smartwatch"), "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]}},
        ],
    },
    "computer": {
        "label": "Computer / Laptop Repair",
        "asset_label": "Computer", "asset_label_plural": "Computers",
        "wo_button": "+ Ticket", "wo_title": "Create Computer Repair Ticket", "wo_noun": "ticket",
        "fields": ["brand", "model", "serial", "cpu", "ram", "storage", "os", "password", "charger_received"],
        "identifier": {"primary": "serial", "allowed": ["serial", "asset_tag", "barcode"]},
        "groups": [
            _g("laptop", "Laptop"), _g("desktop", "Desktop"), _g("all_in_one", "All-in-One"),
            _g("monitor", "Monitor"), _g("printer", "Printer"),
        ],
    },
    "tools": {
        "label": "Tools Repair",
        "asset_label": "Tool", "asset_label_plural": "Tools",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial", "voltage", "fuel_type", "warranty_status"],
        "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]},
        "groups": [
            _g("power_tool", "Power Tool"), _g("hand_tool", "Hand Tool"), _g("battery", "Battery"),
            _g("charger", "Charger"), _g("compressor", "Compressor"),
        ],
    },
    "small_engine": {
        "label": "Small Engine Repair",
        "asset_label": "Equipment", "asset_label_plural": "Equipment",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial", "engine_model", "fuel_type", "hours", "vin_serial"],
        "identifier": {"primary": "serial", "allowed": ["serial", "engine_serial"]},
        "groups": [
            _g("lawn_mower", "Lawn Mower"), _g("generator", "Generator"), _g("pressure_washer", "Pressure Washer"),
            _g("snow_blower", "Snow Blower"), _g("chainsaw", "Chainsaw"),
        ],
    },
    "powersports": {
        "label": "Powersports Repair",
        "asset_label": "Vehicle", "asset_label_plural": "Vehicles",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["vin", "brand", "model", "year", "engine_size", "odometer_hours", "plate_registration"],
        "identifier": {"primary": "vin", "allowed": ["vin", "serial"]},
        "groups": [
            _g("atv", "ATV"), _g("utv", "UTV"), _g("dirt_bike", "Dirt Bike"),
            _g("snowmobile", "Snowmobile"),
            {**_g("jet_ski", "Jet Ski"), "identifier": {"primary": "hin", "allowed": ["hin", "vin", "serial"]}},
        ],
    },
    "auto": {
        "label": "Car / Auto Repair",
        "asset_label": "Vehicle", "asset_label_plural": "Vehicles",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["vin", "make", "model", "year", "trim", "plate", "mileage", "engine", "transmission"],
        "identifier": {"primary": "vin", "allowed": ["vin"]},
        "groups": [
            _g("car", "Car"), _g("truck", "Truck"), _g("suv", "SUV"), _g("van", "Van"),
        ],
    },
    "bike": {
        "label": "Bike / Bicycle / Motorcycle Repair",
        "asset_label": "Bike", "asset_label_plural": "Bikes",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial_vin", "frame_size", "battery_serial", "mileage"],
        "identifier": {"primary": "serial", "allowed": ["serial", "vin"]},
        "groups": [
            {**_g("bicycle", "Bicycle"), "identifier": {"primary": "serial", "allowed": ["serial"]}},
            {**_g("e_bike", "E-Bike"), "identifier": {"primary": "serial", "allowed": ["serial"]}},
            {**_g("motorcycle", "Motorcycle"), "identifier": {"primary": "vin", "allowed": ["vin", "serial"]}},
            {**_g("scooter", "Scooter"), "identifier": {"primary": "vin", "allowed": ["vin", "serial"]}},
        ],
    },
    "marine": {
        "label": "Marine / Vessel Repair",
        "asset_label": "Vessel", "asset_label_plural": "Vessels",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["hin", "vin", "engine_serial", "make", "model", "year", "length", "registration"],
        "identifier": {"primary": "hin", "allowed": ["hin", "vin", "engine_serial"]},
        "groups": [
            {**_g("boat", "Boat"), "identifier": {"primary": "hin", "allowed": ["hin", "engine_serial"]}},
            {**_g("jet_ski", "Jet Ski"), "identifier": {"primary": "hin", "allowed": ["hin", "vin"]}},
            {**_g("outboard_motor", "Outboard Motor"), "identifier": {"primary": "engine_serial", "allowed": ["engine_serial", "serial"]}},
            {**_g("trailer", "Trailer"), "identifier": {"primary": "vin", "allowed": ["vin", "serial"]}},
        ],
    },
    "fleet_truck": {
        "label": "Fleet & Truck Repair",
        "asset_label": "Unit", "asset_label_plural": "Units",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["vin", "unit_number", "make", "model", "year", "plate", "mileage",
                   "engine", "transmission", "dot_number", "gvwr"],
        "identifier": {"primary": "vin", "allowed": ["vin", "serial", "asset_tag"]},
        "groups": [
            _g("truck", "Truck"), _g("tractor", "Tractor"),
            {**_g("trailer", "Trailer"), "identifier": {"primary": "vin", "allowed": ["vin", "serial"]}},
            {**_g("reefer", "Reefer"), "identifier": {"primary": "serial", "allowed": ["serial", "vin"]}},
            _g("van", "Van"), _g("bus", "Bus"),
        ],
    },
    # The four trades below bring their own item form (``item_form``): the fields staff see on an
    # item, in this trade's words. The templates above have none and keep the app's standard form.
    "appliance": {
        "label": "Appliance Repair",
        "asset_label": "Appliance", "asset_label_plural": "Appliances",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial", "condition", "power_source", "purchase_date", "warranty_status"],
        "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]},
        "groups": [
            _g("washing_machine", "Washing machine"), _g("dryer", "Dryer"), _g("fridge", "Fridge"),
            _g("freezer", "Freezer"), _g("dishwasher", "Dishwasher"), _g("range", "Range"), _g("oven", "Oven"),
            _g("cooktop", "Cooktop"), _g("microwave", "Microwave"), _g("air_conditioner", "Air conditioner"),
            _g("vacuum_cleaner", "Vacuum cleaner"), _g("small_appliance", "Small appliance"),
        ],
        "item_form": {
            "change": {"warranty_status": {"type": "select", "options": [
                "In warranty", "Extended warranty", "Out of warranty", "Not sure"]}},
            "only": {"power_source": ["dryer", "range", "oven", "cooktop"]},
            "examples": {"brand": "Whirlpool", "model": "WTW5000DW", "color": "White",
                         "problem": "Won't drain", "reported": "Stops mid-cycle and won't drain"},
            "problems": ["Won't start", "Not heating", "Not cooling", "Leaking", "Noisy", "Error code"],
            "marks": ["Like new", "Scratches", "Dents", "Rust", "Missing parts"],
        },
    },
    "tailoring": {
        "label": "Tailoring & Alterations",
        "asset_label": "Garment", "asset_label_plural": "Garments",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "color", "fabric", "garment_size", "marks",
                   "chest", "shoulders", "waist", "hips", "inseam", "sleeve", "garment_length", "garment_width"],
        "identifier": {"primary": "serial", "allowed": ["serial"], "own": True},
        "groups": [
            _g("shirt", "Shirt"), _g("trousers", "Trousers"), _g("jacket", "Jacket"), _g("suit", "Suit"),
            _g("dress", "Dress"), _g("wedding_dress", "Wedding dress"), _g("skirt", "Skirt"), _g("coat", "Coat"),
            _g("curtain", "Curtain"), _g("other", "Other"),
        ],
        "item_form": {
            "change": {"model": {"label": "Description"}, "color": {"label": "Color"}},
            "only": {
                "chest": ["shirt", "jacket", "suit", "dress", "wedding_dress", "coat", "other"],
                "shoulders": ["shirt", "jacket", "suit", "dress", "wedding_dress", "coat", "other"],
                "waist": ["shirt", "trousers", "jacket", "suit", "dress", "wedding_dress", "skirt", "coat", "other"],
                "hips": ["trousers", "suit", "dress", "wedding_dress", "skirt", "coat", "other"],
                "inseam": ["trousers", "suit", "other"],
                "sleeve": ["shirt", "jacket", "suit", "dress", "wedding_dress", "coat", "other"],
                "garment_width": ["curtain", "other"],
            },
            "examples": {"brand": "Levi's", "model": "Navy wool, two buttons", "color": "Navy",
                         "problem": "Hem to 30 in", "reported": "Shorten the sleeves and take in the waist"},
            "problems": ["Hem", "Take in", "Let out", "Shorten sleeves", "Replace zipper", "Mend a tear"],
            "marks": ["Clean", "Stained", "Torn", "Missing button", "Worn"],
        },
    },
    "watches": {
        "label": "Watch & Clock Repair",
        "asset_label": "Timepiece", "asset_label_plural": "Timepieces",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial", "condition", "reference_number", "movement", "case_material",
                   "strap", "water_resistance", "declared_value"],
        "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]},
        "groups": [
            _g("wristwatch", "Wristwatch"), _g("smartwatch", "Smartwatch"), _g("pocket_watch", "Pocket watch"),
            _g("wall_clock", "Wall clock"), _g("table_clock", "Table clock"),
        ],
        "item_form": {
            "only": {"strap": ["wristwatch", "smartwatch"], "water_resistance": ["wristwatch", "smartwatch"],
                     "movement": ["wristwatch", "pocket_watch", "wall_clock", "table_clock"]},
            "passcode": ["smartwatch"],
            "examples": {"brand": "Seiko", "model": "Prospex", "color": "Black dial",
                         "problem": "Runs slow", "reported": "Stops overnight, loses ten minutes a day"},
            "problems": ["Battery", "Stopped", "Runs slow", "Runs fast", "Cracked crystal", "Broken strap"],
            "marks": ["Like new", "Scratches", "Dents", "Cracked crystal", "Missing links"],
        },
    },
    "jeweler": {
        "label": "Jewelry Repair",
        "asset_label": "Piece", "asset_label_plural": "Jewelry",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "condition", "metal", "purity", "stones", "ring_size", "piece_length", "hallmark",
                   "weight_before", "weight_after", "declared_value"],
        "identifier": {"primary": "serial", "allowed": ["serial"], "own": True},
        "groups": [
            _g("ring", "Ring"), _g("necklace", "Necklace"), _g("bracelet", "Bracelet"), _g("earrings", "Earrings"),
            _g("pendant", "Pendant"), _g("brooch", "Brooch"), _g("other", "Other"),
        ],
        "item_form": {
            "change": {"model": {"label": "Description"}},
            "only": {"ring_size": ["ring"], "piece_length": ["necklace", "bracelet"]},
            "examples": {"brand": "Tiffany & Co.", "model": "Solitaire ring, round diamond", "color": "Gold",
                         "problem": "Loose stone", "reported": "Resize to 7 and check the prongs"},
            "problems": ["Resize", "Loose stone", "Missing stone", "Broken clasp", "Polish", "Solder"],
            "marks": ["Like new", "Scratches", "Bent", "Worn prongs", "Missing stone"],
        },
    },
    "general": {
        "label": "General Repair",
        "asset_label": "Asset", "asset_label_plural": "Assets",
        "wo_button": "+ Order", "wo_title": "Create Work Order", "wo_noun": "order",
        "fields": ["brand", "model", "serial", "condition"],
        "identifier": {"primary": "serial", "allowed": ["serial", "barcode"]},
        "groups": [
            _g("device", "Device"), _g("equipment", "Equipment"), _g("other", "Other"),
        ],
    },
}

TEMPLATE_KEYS = list(TEMPLATES.keys())
DEFAULT_TEMPLATE = "general"

# Legacy Organisation.industry_template values -> canonical new keys, so existing
# orgs keep working before the new Settings picker is wired (Phase 2/3).
LEGACY_ALIASES = {
    "generic": "general",
    "device_repair": "mobile_phone",
    "auto_repair": "auto",
    "tool_repair": "tools",
    "appliance_repair": "general",
    # already-canonical values map to themselves
    "powersports": "powersports",
    "marine": "marine",
    "small_engine": "small_engine",
    # common words people (and integrations) send for a template — QA E5
    "electronics": "general", "consumer_electronics": "general", "watch": "general",
    "watch_repair": "general", "jewellery": "general", "jewelry": "general",
    "phone": "mobile_phone", "phones": "mobile_phone", "mobile": "mobile_phone",
    "phone_repair": "mobile_phone", "cell_phone": "mobile_phone",
    "computers": "computer", "computer_repair": "computer", "laptop": "computer", "pc": "computer",
    "pc_repair": "computer", "bicycle": "bike", "bicycles": "bike", "cycle": "bike", "ebike": "bike",
    "car": "auto", "automotive": "auto", "boat": "marine", "motorcycle": "powersports",
    "truck": "fleet_truck", "fleet": "fleet_truck", "lawn_mower": "small_engine",
}

# What someone picking a trade may call it. Only for what is typed in now (``resolve_template_key``):
# a shop saved under one of the older words above stays on "general" until it picks a trade itself.
INPUT_ALIASES = {
    "appliances": "appliance", "appliance_repair": "appliance", "home_appliances": "appliance", "white_goods": "appliance",
    "tailor": "tailoring", "tailors": "tailoring", "tailoring_and_alterations": "tailoring", "alterations": "tailoring",
    "clothing_alterations": "tailoring", "seamstress": "tailoring", "dressmaker": "tailoring",
    "watch": "watches", "watch_repair": "watches", "watchmaker": "watches", "clock": "watches", "clocks": "watches",
    "clock_repair": "watches", "jewelry": "jeweler", "jewellery": "jeweler", "jewelry_repair": "jeweler",
    "jewellery_repair": "jeweler", "jeweller": "jeweler", "goldsmith": "jeweler",
}

# Starter brand/model data (system rows), focused on what US/CA shops see every day so the
# brand/model pickers are useful on day one. Shops add anything else just by typing it at intake
# (services/asset_catalog.py remembers it). The same brand recurs across templates as separate rows.
_PHONE_BRANDS = ["Apple", "Samsung", "Google", "Motorola", "OnePlus", "LG", "TCL", "Nokia", "Xiaomi"]
_COMPUTER_BRANDS = ["Apple", "Dell", "HP", "Lenovo", "Asus", "Acer", "Microsoft", "MSI", "Razer", "Samsung"]
_CONSOLE_BRANDS = ["Sony", "Microsoft", "Nintendo", "Valve"]
STARTER_BRANDS: dict[str, list[str]] = {
    "mobile_phone": _PHONE_BRANDS,
    "computer":     _COMPUTER_BRANDS,
    "tools":        ["DeWalt", "Makita", "Milwaukee", "Bosch", "Ryobi", "Ridgid", "Craftsman", "Black+Decker", "Metabo HPT", "Hilti"],
    "small_engine": ["Honda", "Briggs & Stratton", "Kohler", "Kawasaki", "Yamaha", "Toro", "Husqvarna", "Stihl", "Echo", "John Deere", "Cub Cadet", "Troy-Bilt", "Generac"],
    "powersports":  ["Polaris", "Can-Am", "Honda", "Yamaha", "Kawasaki", "Suzuki", "Arctic Cat", "Ski-Doo", "Sea-Doo", "Harley-Davidson"],
    "auto":         ["Ford", "Chevrolet", "Toyota", "Honda", "Nissan", "Jeep", "Ram", "GMC", "Hyundai", "Kia", "Subaru", "Volkswagen", "BMW", "Mercedes-Benz", "Tesla"],
    "bike":         ["Trek", "Specialized", "Giant", "Yamaha", "Cannondale", "Santa Cruz", "Rad Power Bikes", "Aventon", "Brompton"],
    "marine":       ["Mercury", "Yamaha", "Suzuki", "Evinrude", "Honda Marine", "Boston Whaler", "Sea Ray", "Bayliner"],
    "fleet_truck":  ["Freightliner", "Peterbilt", "Kenworth", "International", "Volvo", "Mack", "Isuzu", "Hino"],
    "appliance":    ["Whirlpool", "GE", "Samsung", "LG", "Maytag", "KitchenAid", "Frigidaire", "Bosch", "Kenmore", "Electrolux", "Amana", "Speed Queen", "Miele", "Sub-Zero", "Wolf", "Viking", "Thermador", "Haier", "Hisense", "Midea", "Panasonic", "Dyson", "Shark", "Bissell", "Hoover", "Breville"],
    "tailoring":    ["Levi's", "Wrangler", "Ralph Lauren", "Hugo Boss", "Calvin Klein", "Tommy Hilfiger", "Brooks Brothers", "J.Crew", "Banana Republic", "Zara", "H&M", "Burberry", "The North Face", "Patagonia", "Canada Goose", "David's Bridal"],
    "watches":      ["Seiko", "Citizen", "Casio", "Timex", "Rolex", "Omega", "Tissot", "TAG Heuer", "Breitling", "Longines", "Cartier", "Tudor", "Hamilton", "Bulova", "Movado", "Fossil", "Apple", "Samsung", "Garmin", "Howard Miller", "Seth Thomas"],
    "jeweler":      ["Tiffany & Co.", "Cartier", "Pandora", "David Yurman", "Bvlgari", "Van Cleef & Arpels", "Swarovski", "James Avery", "Kendra Scott", "Alex and Ani", "John Hardy", "Mikimoto"],
    "general":      sorted(set(_PHONE_BRANDS + _COMPUTER_BRANDS + _CONSOLE_BRANDS), key=str.lower),
}

_PHONE_MODELS = {
    "Apple": ["iPhone 16 Pro Max", "iPhone 16 Pro", "iPhone 16 Plus", "iPhone 16", "iPhone 16e",
              "iPhone 15 Pro Max", "iPhone 15 Pro", "iPhone 15 Plus", "iPhone 15",
              "iPhone 14 Pro Max", "iPhone 14 Pro", "iPhone 14 Plus", "iPhone 14",
              "iPhone 13 Pro Max", "iPhone 13 Pro", "iPhone 13", "iPhone 13 mini",
              "iPhone 12 Pro Max", "iPhone 12 Pro", "iPhone 12", "iPhone 12 mini",
              "iPhone 11 Pro Max", "iPhone 11 Pro", "iPhone 11", "iPhone SE (3rd gen)", "iPhone SE (2nd gen)",
              "iPhone XR", "iPhone XS Max", "iPhone XS", "iPhone X",
              "iPad Pro 13-inch (M4)", "iPad Pro 11-inch (M4)", "iPad Air (M2)", "iPad (10th gen)", "iPad mini (6th gen)",
              "Apple Watch Series 10", "Apple Watch Series 9", "Apple Watch Ultra 2", "Apple Watch SE"],
    "Samsung": ["Galaxy S25 Ultra", "Galaxy S25+", "Galaxy S25", "Galaxy S24 Ultra", "Galaxy S24+", "Galaxy S24", "Galaxy S24 FE",
                "Galaxy S23 Ultra", "Galaxy S23+", "Galaxy S23", "Galaxy S23 FE", "Galaxy S22 Ultra", "Galaxy S22", "Galaxy S21",
                "Galaxy Z Fold6", "Galaxy Z Flip6", "Galaxy Z Fold5", "Galaxy Z Flip5",
                "Galaxy A55", "Galaxy A54", "Galaxy A35", "Galaxy A25", "Galaxy A15", "Galaxy Tab S9", "Galaxy Tab A9"],
    "Google": ["Pixel 9 Pro XL", "Pixel 9 Pro", "Pixel 9", "Pixel 9 Pro Fold", "Pixel 8 Pro", "Pixel 8", "Pixel 8a",
               "Pixel 7 Pro", "Pixel 7", "Pixel 7a", "Pixel 6 Pro", "Pixel 6", "Pixel 6a"],
    "Motorola": ["moto g Power", "moto g Stylus", "moto g play", "razr+", "razr", "edge"],
    "OnePlus": ["OnePlus 13", "OnePlus 12", "OnePlus 11", "OnePlus Nord N30"],
}
_COMPUTER_MODELS = {
    "Apple": ["MacBook Air 13-inch (M3)", "MacBook Air 15-inch (M3)", "MacBook Air 13-inch (M2)", "MacBook Air (M1)",
              "MacBook Pro 14-inch (M4)", "MacBook Pro 16-inch (M4)", "MacBook Pro 14-inch (M3)", "MacBook Pro 13-inch (M2)",
              "iMac 24-inch (M4)", "iMac 24-inch (M3)", "Mac mini (M4)", "Mac Studio"],
    "Dell": ["XPS 13", "XPS 15", "XPS 16", "Inspiron 14", "Inspiron 15", "Inspiron 16", "Latitude 5440", "Latitude 7440",
             "Vostro 15", "Alienware m16", "OptiPlex 7010"],
    "HP": ["Pavilion 15", "Pavilion x360", "Envy x360", "Spectre x360", "EliteBook 840", "ProBook 450", "Victus 15", "OMEN 16", "HP 15 Laptop"],
    "Lenovo": ["ThinkPad X1 Carbon", "ThinkPad T14", "ThinkPad E14", "IdeaPad 3", "IdeaPad 5", "IdeaPad Flex 5", "Yoga 7", "Legion 5", "ThinkCentre M70"],
    "Asus": ["Zenbook 14", "Vivobook 15", "ROG Zephyrus G14", "ROG Strix G16", "TUF Gaming A15"],
    "Acer": ["Aspire 5", "Swift 3", "Nitro 5", "Predator Helios 16", "Chromebook 314"],
    "Microsoft": ["Surface Laptop 7", "Surface Laptop 5", "Surface Pro 11", "Surface Pro 9", "Surface Go 4"],
}
_CONSOLE_MODELS = {
    "Sony": ["PlayStation 5 Pro", "PlayStation 5", "PlayStation 5 Digital", "PlayStation 4 Pro", "PlayStation 4", "DualSense Controller"],
    "Microsoft": ["Xbox Series X", "Xbox Series S", "Xbox One X", "Xbox One S", "Xbox Wireless Controller"],
    "Nintendo": ["Switch OLED", "Switch", "Switch Lite", "Joy-Con"],
    "Valve": ["Steam Deck OLED", "Steam Deck"],
}


def _merge_models(*parts: dict) -> dict:
    out: dict[str, list[str]] = {}
    for p in parts:
        for b, ms in p.items():
            out.setdefault(b, [])
            out[b] += [m for m in ms if m not in out[b]]
    return out


STARTER_MODELS: dict[str, dict[str, list[str]]] = {
    "mobile_phone": _PHONE_MODELS,
    "computer": _merge_models(_COMPUTER_MODELS, {"Samsung": ["Galaxy Book4", "Galaxy Book3"]}),
    "watches": {
        "Seiko": ["Seiko 5 Sports", "Prospex", "Presage", "Astron"],
        "Citizen": ["Eco-Drive", "Promaster", "Tsuyosa"],
        "Casio": ["G-Shock", "Edifice", "Baby-G"],
        "Rolex": ["Submariner", "Datejust", "Oyster Perpetual", "Day-Date", "GMT-Master II", "Explorer"],
        "Omega": ["Speedmaster", "Seamaster", "Constellation", "De Ville"],
        "Tissot": ["PRX", "Le Locle", "Seastar"],
        "TAG Heuer": ["Carrera", "Aquaracer", "Monaco", "Formula 1"],
        "Apple": ["Apple Watch Series 10", "Apple Watch Series 9", "Apple Watch Ultra 2", "Apple Watch SE"],
        "Samsung": ["Galaxy Watch7", "Galaxy Watch Ultra", "Galaxy Watch6"],
    },
    "general": _merge_models(_PHONE_MODELS, _COMPUTER_MODELS, _CONSOLE_MODELS),
    "auto": {
        "Toyota": ["Corolla", "Camry", "RAV4", "Tacoma", "Highlander", "Tundra"],
        "Honda": ["Civic", "Accord", "CR-V", "Pilot", "HR-V"],
        "Ford": ["F-150", "Escape", "Explorer", "Mustang", "Bronco", "Ranger"],
        "Chevrolet": ["Silverado 1500", "Equinox", "Malibu", "Tahoe", "Traverse"],
    },
}


# ── Read helpers ─────────────────────────────────────────────────────────────
def normalize_template_key(key: Optional[str]) -> str:
    """Map any stored/legacy value onto a canonical template key."""
    k = (key or "").strip().lower()
    if k in TEMPLATES:
        return k
    return LEGACY_ALIASES.get(k, DEFAULT_TEMPLATE)


def resolve_template_key(key: Optional[str]) -> Optional[str]:
    """Like normalize_template_key, but None for a value that isn't a template or known alias
    (normalize falls back to "general", which is right for stored data but hides a typo on input)."""
    k = (key or "").strip().lower().replace("-", "_").replace(" ", "_")
    if k in TEMPLATES:
        return k
    return INPUT_ALIASES.get(k) or LEGACY_ALIASES.get(k)


def template(key: Optional[str]) -> dict:
    return TEMPLATES[normalize_template_key(key)]


def template_list() -> list[dict]:
    """[{key, label, asset_label, asset_label_plural, wo_button, group_count}] for the settings picker."""
    out = []
    for k, t in TEMPLATES.items():
        out.append({"key": k, "label": t["label"], "asset_label": t["asset_label"],
                    "asset_label_plural": t.get("asset_label_plural") or t["asset_label"] + "s",
                    "wo_button": t["wo_button"], "group_count": len(t["groups"]), "own_form": "item_form" in t})
    return out


def wo_button(key: Optional[str]) -> str:
    return template(key)["wo_button"]


def asset_label(key: Optional[str]) -> str:
    return template(key)["asset_label"]


def groups(key: Optional[str]) -> list[dict]:
    # Each group carries its effective identifier rule so the asset/create forms can
    # narrow the serial-type fields further when a group overrides the template
    # (e.g. a Jet Ski under a Marine shop → HIN, a Trailer under Auto → VIN/serial).
    return [{"key": g["key"], "label": g["label"], "identifier": identifier_rule(key, g["key"])}
            for g in template(key)["groups"]]


def _group_def(key: Optional[str], group_key: Optional[str]) -> Optional[dict]:
    if not group_key:
        return None
    for g in template(key)["groups"]:
        if g["key"] == group_key:
            return g
    return None


def identifier_rule(key: Optional[str], group_key: Optional[str] = None) -> dict:
    """Effective {primary, allowed} for a template (+ optional group override)."""
    t = template(key)
    g = _group_def(key, group_key)
    rule = (g or {}).get("identifier") or t["identifier"]
    return {"primary": rule["primary"], "allowed": list(rule["allowed"]), **({"own": True} if rule.get("own") else {})}


# ── Trades with their own item form ──────────────────────────────────────────
BUILT_IN = ("brand", "model", "color", "condition")      # kept in the item's own columns, not in custom_data


def has_item_form(key: Optional[str]) -> bool:
    return "item_form" in template(key)


def own_numbers(key: Optional[str]) -> bool:
    """A trade whose items carry no number (garments, jewelry): the shop's own is given, never asked for."""
    return bool(template(key)["identifier"].get("own"))


def number_note(key: Optional[str]) -> dict:
    """Goes with an item where screens say "Serial": there is none on a garment or a ring."""
    return {"own_number": True} if own_numbers(key) else {}


def item_form(key: Optional[str]) -> Optional[dict]:
    """What the trade's item form adds to the standard one, or None: its own fields (kept in the
    item's custom_data), other names for the built-in ones, which kinds have an unlock code, and
    examples for the boxes."""
    t = template(key)
    form = t.get("item_form")
    if form is None:
        return None
    names = {g["key"]: g["label"] for g in t["groups"]}
    fields = field_schema(key)
    return {
        "fields": [{**f, "groups": [names[g] for g in form.get("only", {}).get(f["key"], [])]}
                   for f in fields if f["key"] not in BUILT_IN and f["type"] != "identifier"],
        "labels": {f["key"]: f["label"] for f in fields if f["key"] in BUILT_IN},
        "passcode_groups": [names[g] for g in form.get("passcode", [])],
        "examples": dict(form.get("examples", {})),
        "problems": list(form["problems"]), "marks": list(form["marks"]),      # one-tap words in the phone app
    }


def item_type(key: Optional[str], given: Optional[str]) -> str:
    """An item's type when nobody picked one: "Device", or the trade's own word for its items."""
    given = (given or "").strip()
    return asset_label(key) if has_item_form(key) and given in ("", "Device") else given or "Device"


def name_item(item) -> None:
    """A garment or a ring saved without a brand or description is called what it is ("Shirt"), so
    lists, labels and the customer's page name it instead of showing a dash."""
    if own_numbers(item.template_key) and not (item.brand or "").strip() and not (item.model or "").strip():
        item.model = item.asset_type


def field_schema(key: Optional[str], group_key: Optional[str] = None) -> list[dict]:
    """Ordered fields for a template. Identifier fields whose concrete kind is
    group-dependent (serial_vin / vin_serial) are resolved via the group rule."""
    t = template(key)
    rule = identifier_rule(key, group_key)
    out = []
    for fk in t["fields"]:
        base = FIELD_LIBRARY.get(fk)
        if not base:
            continue
        f = {"key": fk, **base, **t.get("item_form", {}).get("change", {}).get(fk, {})}
        if fk in ("serial_vin", "vin_serial"):
            f = {**f, "identifier_kind": rule["primary"],
                 "label": IDENTIFIER_LABELS.get(rule["primary"], f["label"])}
        out.append(f)
    return out


def describe(key: Optional[str]) -> dict:
    """One object that powers a settings preview / the asset forms."""
    ck = normalize_template_key(key)
    t = TEMPLATES[ck]
    return {
        "key": ck, "label": t["label"],
        "asset_label": t["asset_label"], "asset_label_plural": t["asset_label_plural"],
        "wo_button": t["wo_button"], "wo_title": t["wo_title"], "wo_noun": t["wo_noun"],
        "groups": groups(ck),
        "identifier": identifier_rule(ck),
        "fields": field_schema(ck),
        "item_form": item_form(ck),
    }


# ── Seeding ──────────────────────────────────────────────────────────────────
async def ensure_industry_seed(db: AsyncSession, org_id: str,
                               only_template: Optional[str] = None) -> dict:
    """Materialise default groups, identifier rules and starter brands/models for
    an org. Idempotent — safe to call repeatedly, and concurrently: every insert is
    insert-or-ignore and ids are re-read afterwards, so a seed that lost the race
    to another request reuses the winner's rows. Never touches another template's
    rows. Returns a small summary of what this call created.

    Groups are written before identifier rules are read, so a racing seed waits on
    the winner's group rows (Postgres row lock / SQLite write lock) and then reads
    the winner's committed rules — that is what keeps the template-wide rule
    (asset_group_id NULL, which no unique constraint covers) single.

    Import models lazily to avoid a circular import at module load."""
    from backend.models import AssetBrand, AssetGroup, AssetIdentifierRule, AssetModel

    keys = [normalize_template_key(only_template)] if only_template else TEMPLATE_KEYS
    created = {"groups": 0, "rules": 0, "brands": 0, "models": 0}

    async def group_ids(tk: str) -> dict:
        return dict((await db.execute(select(AssetGroup.key, AssetGroup.id).where(
            AssetGroup.org_id == org_id, AssetGroup.template_key == tk))).all())

    async def brand_ids(tk: str) -> dict:
        return dict((await db.execute(select(AssetBrand.name, AssetBrand.id).where(
            AssetBrand.org_id == org_id, AssetBrand.template_key == tk,
            AssetBrand.asset_group_id.is_(None)))).all())

    for tk in keys:
        t = TEMPLATES[tk]

        # 1) groups (scoped by org+template — never cross-template)
        existing_groups = await group_ids(tk)
        missing = [(i, g) for i, g in enumerate(t["groups"]) if g["key"] not in existing_groups]
        for i, g in missing:
            if await insert_ignore(db, AssetGroup, org_id=org_id, template_key=tk, key=g["key"],
                                    label=g["label"], sort_order=i, is_system=True):
                created["groups"] += 1
        if missing:
            existing_groups = await group_ids(tk)

        # 2) identifier rules — template default (asset_group_id null) + per-group
        have_rules = set((await db.execute(select(AssetIdentifierRule.asset_group_id).where(
            AssetIdentifierRule.org_id == org_id, AssetIdentifierRule.template_key == tk))).scalars().all())
        wanted = [(None, t["identifier"])] + [(existing_groups[g["key"]], g["identifier"])
                                              for g in t["groups"] if "identifier" in g]
        for gid, rule in wanted:
            if gid not in have_rules and await insert_ignore(
                    db, AssetIdentifierRule, org_id=org_id, template_key=tk, asset_group_id=gid,
                    primary_kind=rule["primary"], allowed_kinds=list(rule["allowed"]), is_system=True):
                created["rules"] += 1

        # 3) starter brands (template-wide: asset_group_id null)
        existing_brands = await brand_ids(tk)
        missing = [(i, n) for i, n in enumerate(STARTER_BRANDS.get(tk, [])) if n not in existing_brands]
        for i, name in missing:
            if await insert_ignore(db, AssetBrand, org_id=org_id, template_key=tk, asset_group_id=None,
                                    name=name, sort_order=i, is_system=True):
                created["brands"] += 1
        if missing:
            existing_brands = await brand_ids(tk)

        # 4) starter models under those brands
        for brand_name, models in STARTER_MODELS.get(tk, {}).items():
            brand_id = existing_brands.get(brand_name)
            if not brand_id:
                continue
            have_models = set((await db.execute(select(AssetModel.name).where(
                AssetModel.org_id == org_id, AssetModel.template_key == tk,
                AssetModel.brand_id == brand_id))).scalars().all())
            for i, mname in enumerate(models):
                if mname not in have_models and await insert_ignore(
                        db, AssetModel, org_id=org_id, template_key=tk, brand_id=brand_id,
                        name=mname, sort_order=i, is_system=True):
                    created["models"] += 1

    await db.commit()
    return created
