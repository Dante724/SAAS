"""Words for the pages. Product facts come from the live site; appliances run on the general template."""

NAV = [("Phones & computers", "phone-repair", "repair-lab-2-600", "IMEI, passcode, storage"),
       ("Vehicles", "auto-repair", "mechanic-stool-600", "VIN, plate, mileage"),
       ("Appliances", "appliance-repair", "washer-600", "Brand, model, serial"),
       ("Small engines & tools", "small-engine-repair", "generator-red-600", "Serial, hours, warranty"),
       ("Marine", "marine-repair", "boat-engine-600", "Hull ID, engine serial"),
       ("Tailoring, watches & more", "general-repair", "tailor-fitting-1280", "A general template")]

ALL = [("One list of customers", "Every past job, what it was for and what they've spent, on one page."),
       ("Payroll from closed jobs", "Technician commission and hours post when the job closes, ready for the pay run.", "Pro")]

TRADES = {
 "phone-repair": dict(name="Phones and computers", h1="Phone and computer repair software", pic="repair-lab-2-960", alt="A technician repairing a phone at a bench", pos="28% 50%", tpl="Electronics",
  lede="For shops that fix phones, tablets, laptops and desktops. Record the IMEI or serial number at check-in, send the estimate and get each line approved on the customer's phone.",
  job=("iPhone 14 Pro", "WO-1042"),
  fields=[("Device", "Apple iPhone 14 Pro"), ("IMEI", "35 291811 402177 3"), ("Passcode", "Stored encrypted"), ("Storage", "256 GB"), ("Customer says", "Dropped it in the pool. Won't charge."), ("Photos", "3 taken at the counter")],
  who=["Cell phone repair stores", "Computer and laptop repair shops", "Tablet and console repair benches", "Refurbishers that sell devices too", "Repair chains with several stores", "Shops with a counter and a separate workshop"],
  steps=["Pick the device. Teckli asks for the IMEI or serial and stores the passcode encrypted.", "On Pro, AI turns “dropped in the pool, won't charge” into draft lines. You check the prices.", "The customer approves each line on their phone and signs.", "Scan the box when the screen arrives. It's charged to that repair.", "The tracking link says it's ready. They pay at the counter."],
  feats=[("Extra work waits for a yes", "Found a cracked back glass mid-repair? The customer ticks it and confirms. Nothing is added unless they approve."), ("Screens and batteries booked to the job", "Order parts from the ticket. Scan them when they arrive and they're charged to the right repair.", "Pro"), ("Sell accessories and refurbs", "Quick POS for cases, chargers and refurbished devices."), ("Customers who never have to call", "A tracking link shows the status, photos and the ready time."), ("Know what each repair earns", "Parts cost, labor and technician commission post to every job.", "Pro"), ("Passcodes kept private", "Encrypted at rest and only visible to staff whose role allows it.")],
  faq=[("Does Teckli record IMEI numbers?", "Yes. It asks for the IMEI on phones and tablets and the serial number on computers, and keeps it on the device's history."), ("Are customer passcodes stored safely?", "Passcodes are encrypted at rest and only visible to staff whose role allows it."), ("Can I sell accessories and refurbished devices?", "Yes. The built-in POS handles retail sales alongside repairs."), ("Do customers get updates without calling the shop?", "Yes. Each repair has a tracking link with status, photos and the ready time, and updates go out by SMS, WhatsApp or email.")]),
 "auto-repair": dict(name="Vehicles", h1="Auto repair shop software for cars, trucks, RVs and bikes", pic="mechanic-stool-960", alt="A mechanic working on a pickup's front brake", pos="62% 50%", tpl="Vehicles",
  lede="From a family hatchback to a fleet truck or an RV. Check vehicles in by VIN or plate, send the estimate, and let customers approve each line from their phone.",
  job=("2019 Honda CR-V", "WO-1047"),
  fields=[("Vehicle", "2019 Honda CR-V"), ("VIN", "Kept on its history"), ("Plate", "Finds the vehicle again"), ("Mileage", "61,240 miles"), ("Customer says", "Grinding when I brake, and it pulls left."), ("Photos", "4 taken at check-in")],
  who=["Independent auto repair shops", "Truck and fleet service shops", "RV service centers", "Motorcycle and e-bike workshops", "Tire, brake and quick-service shops", "Multi-bay and multi-location garages"],
  steps=["Find the vehicle by VIN or plate, log the mileage and take photos.", "On Pro, AI turns “grinding when braking” into an inspection, pads and rotors. You check the prices.", "The customer approves each line on their phone and signs.", "Received parts are charged to the right vehicle.", "Record the payment at the counter. Hours post when the job closes."],
  feats=[("Declined work is saved", "What they turn down today is there for the next visit."), ("Parts booked to the job", "Order from the repair order. Received parts are costed into the margin.", "Pro"), ("Fleet-ready", "Unit numbers and account billing, with every service on the vehicle's history."), ("Bays that keep moving", "A job board shows what's waiting on parts, approval or a technician."), ("Payroll from closed jobs", "Commission and hours post when the job closes, ready for the pay run.", "Pro"), ("One history per vehicle", "Every visit stays on the vehicle, found by VIN or plate.")],
  faq=[("Does Teckli work for truck, fleet and RV repair?", "Yes. The vehicle template covers cars, trucks, RVs and bikes, with unit numbers and account billing for fleets."), ("Can customers approve repairs by text?", "Yes. They get a link by SMS or WhatsApp, approve each line and sign on their phone."), ("Does it keep each vehicle's service history?", "Every job stays on the vehicle's record, found by VIN or plate.")]),
 "appliance-repair": dict(name="Appliances", h1="Appliance repair software", pic="washer-960", alt="A white front-loading washing machine in a laundry room", pos="50% 50%", tpl="general",
  lede="For shops that fix washers, dryers, fridges, dishwashers and ovens. Keep the serial number on file, send the estimate and get each line approved on the customer's phone.",
  job=("Front-load washer", "WO-1063"),
  fields=[("Appliance", "Front-load washer"), ("Brand and model", "Typed once, then remembered"), ("Serial number", "Kept on its history"), ("Assigned to", "Alex"), ("Customer says", "Won't drain, and it bangs on the spin cycle."), ("Photos", "2 taken at check-in")],
  who=["Washer and dryer repair", "Fridge and freezer repair", "Dishwasher, oven and range repair", "Used appliance dealers with a bench", "Shops that fix a mix of things", "Repair shops with several locations"],
  steps=["Record the brand, model and serial number, and what the customer says.", "On Pro, AI turns “won't drain” into draft labor and parts lines. You check the prices.", "The customer approves each line on their phone and signs.", "Scan the pump or belt when it arrives. It's charged to that job.", "The tracking link says it's done. Record the payment and close the job."],
  feats=[("The serial number, every time", "Look up an appliance and see every past repair on it."), ("Everyone's day, side by side", "Each person has a column and each job has a time, so you can see who has room."), ("Approval before the work", "Customers approve each line from their phone. Nothing is added unless they say yes."), ("Belts, pumps and seals in stock", "Set a minimum for each part. Stock counts down as parts go onto jobs.", "Shop"), ("Bookings from real time slots", "Customers pick a time online and get a reminder."), ("Payroll from closed jobs", "Commission and hours post when the job closes, ready for the pay run.", "Pro")],
  faq=[("Is there a template for appliances?", "Appliances start from the general template, which keeps the brand, model and serial number of each item."), ("Can I track repairs by serial number?", "Yes. The serial number stays with the appliance, and every job stays on its history."), ("We also fix other things. Is that a problem?", "No. The general template suits shops with a mix of repairs, all in one account.")]),
 "small-engine-repair": dict(name="Small engines and tools", h1="Small engine and power tool repair software", pic="generator-red-960", alt="A red portable generator on grass", pos="52% 50%", tpl="Tools & small engine",
  lede="For outdoor power equipment and workshop tools. Capture engine hours or voltage at intake, separate warranty from paid work, and keep the seasonal rush moving.",
  job=("Portable generator", "WO-1051"),
  fields=[("Item", "Portable generator"), ("Brand and model", "Quick-pick common brands"), ("Serial number", "Kept on its history"), ("Engine hours", "212"), ("Warranty", "Paid repair"), ("Customer says", "Won't start after winter.")],
  who=["Lawn mower and outdoor power equipment shops", "Chainsaw and trimmer dealers with a bench", "Generator repair and service", "Power tool repair centers", "Rental yards that service their own fleet", "Seasonal repair shops"],
  steps=["Record the serial and engine hours, or the voltage for cordless tools.", "On Pro, AI turns “won't start after winter” into draft lines. You check the prices.", "The customer approves extra work line by line.", "Received parts are booked to the right repair.", "Sell blades, oil and filters at the same counter."],
  feats=[("Warranty and paid, side by side", "Mark each job warranty or paid and keep the paperwork straight."), ("Seasonal bookings", "Online booking with real time slots, so tune-ups are scheduled before spring."), ("Approval on the customer's phone", "Customers approve extra work line by line."), ("Parts that know their job", "Order from the ticket and book parts to the right repair.", "Pro"), ("Sell parts and equipment", "Quick POS for blades, oil, filters and new equipment."), ("Hours on record", "Engine hours and serial numbers stay with the machine.")],
  faq=[("Can I separate warranty work from paid repairs?", "Yes. Each job records its warranty status so warranty and paid work stay separate in reports."), ("Can customers book a tune-up online?", "Yes. Online booking shows real available time slots and sends reminders."), ("Does it handle both engines and cordless tools?", "Yes. The same template captures engine hours for small engines and voltage for power tools.")]),
 "marine-repair": dict(name="Marine", h1="Marine service and boat repair software", pic="boat-engine-960", alt="A mechanic working on an outboard engine on the water", pos="50% 35%", tpl="Marine",
  lede="Built for boatyards and outboard shops, from winterizing to a full repower. Record the hull ID and engine serial, send estimates and get approvals before you start.",
  job=("19 ft center console", "WO-1056"),
  fields=[("Boat", "19 ft center console"), ("Hull ID", "Kept on its history"), ("Engine serial", "On the boat's record"), ("Length", "19 ft"), ("Customer says", "Won't idle, and it stalls in gear."), ("Photos", "5 taken at haul-out")],
  who=["Boatyards and marinas with a service department", "Outboard and inboard engine shops", "Fiberglass and gelcoat repair shops", "Trailer service and repair", "Dealers with a service bench"],
  steps=["Record the hull ID, the engine serial and the boat's length.", "On Pro, AI turns “won't idle” into a diagnostic, fuel service and parts. You check the prices.", "Owners approve each line from their phone, wherever they are.", "Impellers and filters are charged to the right boat when they arrive.", "Record the payment at the dock office."],
  feats=[("Hull ID and engine serial on file", "Record both at check-in, and every job stays on the boat's history."), ("Approval before you start", "Owners approve each line from their phone, wherever they are."), ("Parts booked to the job", "Impellers, filters and lower-unit parts are written off to the right boat.", "Shop"), ("Seasonal scheduling", "Winterizing and spring commissioning booked online with reminders."), ("Photos at haul-out", "Condition photos stay on the job, not in somebody's camera roll."), ("Payroll from closed jobs", "Hours and commission post when the job closes.", "Pro")],
  faq=[("Can I track more than one engine per boat?", "Teckli records the hull ID and one engine serial on the boat. For twin engines, add each engine as its own item."), ("Can owners approve work remotely?", "Yes. They approve each line and sign from a link on their phone."), ("Does it handle winterizing bookings?", "Yes. Online booking and reminders cover seasonal work like winterizing and commissioning.")]),
 "general-repair": dict(name="Tailoring, watches and more", h1="Software for tailors, watchmakers and everyone else", pic="tailor-fitting-1280", alt="A tailor measuring a customer in a suit shop", pos="50% 62%", tpl="general",
  lede="Suits, watches, jewelry, bowling balls. If it comes over the counter with a name and a due date, the general template covers it.",
  job=("Two-piece suit", "WO-1060"),
  fields=[("Item", "Two-piece suit"), ("Assigned to", "Jordan"), ("Customer says", "The sleeves and pants are long."), ("Work", "Sleeves, hem, jacket sides"), ("Estimate", "$103.00"), ("Photos", "2 taken at the fitting")],
  who=["Tailors and alteration shops", "Watch repair", "Jewelry repair and stone setting", "Bowling pro shops", "Shops that fix a mix of things"],
  steps=["Write down the item and what the customer wants.", "Add the lines and prices, or pick from your own services.", "The customer approves each line on their phone and signs.", "Stock counts down as items go onto the job.", "They get the message, pay at the counter and take it home."],
  feats=[("Every job has a due date", "See what's due today and what's late, for the whole shop."), ("Photos on the job", "Before and after, kept with the work order."), ("Bookings from real time slots", "Customers pick a fitting or drop-off time online."), ("One inbox", "SMS, WhatsApp and email on the same screen."), ("Sell over the same counter", "Quick POS for straps, belts, laces and polish."), ("Tasks with a name on them", "Each one has an owner, a due time and the job it belongs to.")],
  faq=[("Will it ask me for an IMEI or a VIN?", "No. The general template leaves those out."), ("Can I change my trade later?", "Yes. Change what you repair in Settings at any time. Existing jobs keep their own details.")]),
}

COST = ("What does it cost?", "Teckli starts at $29 a month for up to 2 people. Shop is $69 a month for 4 people and adds inventory, barcode scanning and reports. Pro is $129 and adds purchase orders, payroll and AI estimate drafting. Every trial includes all Pro features for 14 days, no card.")
MOVE = ("Can I bring my existing records?", "Yes. Send an export from your current system or spreadsheets and we bring customers, devices and stock across, free on every plan. You can take your first job the day you sign up.")

FAQ = [
 ("What kinds of business is Teckli for?", "Any business that takes in jobs, sells and sends invoices. Phones and computers, vehicles, power tools and small engines, and boats each have their own check-in fields. A general template covers appliances, watches, jewelry, tailoring, bowling and other work. You pick yours when you sign up and can change it in Settings."),
 ("Can customers approve estimates on their phone?", "Yes. Customers get a link, approve each line of the estimate and sign on their phone. If you find more work mid-repair, they choose what to add. Nothing is added unless they approve it."),
 ("How long does it take to switch?", "You can take your first job the day you sign up. Send us an export from your current system or spreadsheets and we bring customers, devices and stock across, free on every plan."),
 ("Is there a contract?", "No. Every plan is month to month, with no setup fee, and you can cancel in two clicks."),
 ("What happens to my data if I leave?", "It's yours. You can export your lists and reports to CSV or Excel. If you cancel, your account becomes read-only so you can still export."),
]
FAQ_MORE = [
 ("What's the difference between Solo, Shop and Pro?", "Solo ($29 a month) is for up to 2 people at one location and 150 new jobs a month. Shop ($69 for the first location) includes 4 team members and unlimited jobs, and adds inventory, scanning, the time clock, reports and automatic notifications. Pro ($129 for the first location) includes 8 team members and adds purchase orders, payroll and commissions, stock transfers, AI estimate drafting, QuickBooks Online export, single sign-on and API keys. Yearly billing gets 2 months free."),
 ("Does Teckli work with QuickBooks, Stripe or Square?", "On Pro, Teckli sends invoices and payments to QuickBooks Online. Online card payments through Stripe and Square are coming. Until then, take cards on your own terminal and record the payment in Teckli."),
 ("Will AI ever message my customers by itself?", "No. Teckli AI drafts estimates, replies and summaries, and a person on your team decides what gets sent."),
 ("Do I need special hardware?", "No. Teckli runs in any modern browser on a computer, tablet or phone, and works with standard barcode scanners, label printers and receipt printers."),
]

# feature, Solo, Shop, Pro
TABLE = [
 ("Team members included", "2", "4", "8"), ("New jobs a month", "150", "Unlimited", "Unlimited"), ("Locations", "1", "$49 each extra", "$79 each extra"), ("Extra team members", "", "$6 each", "$6 each"),
 ("Work orders, estimates and invoices", 1, 1, 1), ("Approval and signature on the customer's phone", 1, 1, 1), ("Quick POS, customer portal and online booking", 1, 1, 1), ("Teckli Go phone app", 1, 1, 1), ("AI job summaries and reply suggestions", 1, 1, 1),
 ("Inventory, stock and suppliers", 0, 1, 1), ("Barcodes, labels and scanning", 0, 1, 1), ("Time clock and timesheets", 0, 1, 1), ("Reports and analytics", 0, 1, 1), ("Automatic customer notifications", 0, 1, 1),
 ("Purchase orders", 0, 0, 1), ("Payroll and commissions", 0, 0, 1), ("Stock transfers between locations", 0, 0, 1), ("AI estimate drafting and parts recognition", 0, 0, 1), ("QuickBooks Online export", 0, 0, 1), ("Single sign-on and API keys", 0, 0, 1),
]

WITHOUT = [("Line-by-line approval with a signature", "Built in", "Paper, or a separate app"), ("Parts booked to the job on arrival", "Automatic", "Typed in again by hand"), ("Payroll and commissions from closed jobs", "On Pro", "A spreadsheet or an add-on"), ("Draft estimates from the customer's words", "On Pro, and in every trial", "Typed up from notes"), ("Check-in fields for your trade", "Ready when you sign up", "The same form for everything")]

AI = [("Estimate drafting", "Pro", "Draft labor and parts lines from the customer's words. You check every line and set the prices."), ("Job summaries", "All plans", "Notes, status changes and messages, summarized for whoever picks the job up next."), ("Reply suggestions", "All plans", "Answer “is it ready?” in one tap, with the job's real status."), ("Parts recognition", "Pro", "Paste a supplier list and get line items with quantities and prices.")]
SAFE = [("Encryption", "Device passcodes and integration keys are encrypted at rest. Everything travels over HTTPS."), ("Roles", "Permissions per screen and record, with limits on refunds and discounts."), ("Audit log", "Who changed a price, voided a sale or ran payroll, recorded and searchable."), ("Sign-in", "Two-factor for everyone, single sign-on on Pro, and sign out every device in one click."), ("Export", "Lists and reports to CSV or Excel, including after you cancel.")]
ABOUT = [("Nothing added without a yes", "Customers approve every line and sign. Extra work found mid-repair waits for their tick."), ("AI drafts. A person sends.", "Teckli AI never messages a customer on its own. Every AI screen also has a manual path."), ("Your data is yours", "Export your lists and reports to CSV or Excel, including after you cancel. It is never pooled into a shared model."), ("We move you in", "Send us an export from your current system or spreadsheets and we bring it across, free, on every plan."), ("Prices on the page", "Three plans, published. Month to month, no setup fee, no contract."), ("Every bench, one system", "Phones to fleets, washers to outboards. Your trade sets the check-in fields, with a general template for everything else.")]

# Home page, after a visitor picks a trade: first headline line (two parts), pitch, question heading, trade page, link words, questions
def _q(slug):
    return TRADES[slug]["faq"]


PITCH = {
 "phone": ("You fix ", "phones.", "IMEI and passcode at check-in. Each line approved on the customer's phone, with a link to follow the repair.", "Phone repair, answered.", "phone-repair", "Phone repair", _q("phone-repair")),
 "car": ("You fix ", "cars.", "Check in by VIN or plate. Customers approve each line from their phone, and every visit stays on the vehicle.", "Auto repair, answered.", "auto-repair", "Auto repair", _q("auto-repair")),
 "washer": ("You fix ", "appliances.", "Brand, model and serial number on file. Customers approve each line before you start the repair.", "Appliance repair, answered.", "appliance-repair", "Appliance repair", _q("appliance-repair")),
 "engine": ("You fix ", "small engines.", "Engine hours and serial at check-in. Warranty kept apart from paid work, and tune-ups booked online.", "Small engine repair, answered.", "small-engine-repair", "Small engine repair", _q("small-engine-repair")),
 "boat": ("You fix ", "boats.", "Hull ID and engine serial on file. Owners approve each line from wherever they are, before you start.", "Boat repair, answered.", "marine-repair", "Boat repair", _q("marine-repair")),
 "suit": ("You make ", "it fit.", "Every suit and dress has a name, a due date and photos. Customers pick a fitting time online.", "Tailoring, answered.", "general-repair", "Tailoring", [
   ("Can customers book a fitting online?", "Yes. They pick from real time slots and get a reminder."),
   ("Can I keep photos from the fitting?", "Yes. Photos stay with the work order, before and after."),
   _q("general-repair")[0]]),
 "watch": ("You keep ", "it ticking.", "Every watch has its serial number, photos and a due date. Customers approve the work before you begin.", "Watch repair, answered.", "general-repair", "Watch repair", [
   ("Can I keep a watch's serial number?", "Yes. The general template keeps the brand, model and serial number, and every job stays on the watch's history."),
   ("Can I sell straps over the same counter?", "Yes. Quick POS handles retail sales alongside repairs."),
   _q("general-repair")[0]]),
}

# Search: title and description for each page, and the address it takes when it goes live. None of these show on the page.
SEO = {
 "index": ("", "All-in-One Business Management Software | Teckli", "Run jobs, customers, stock, staff and payments in one place. For repair shops, tailors, jewelers and service businesses. 14-day trial, from $29/mo."),
 "product": ("product/", "Repair Shop Software Features: Approvals, Parts & POS | Teckli", "Every Teckli feature: IMEI, VIN or HIN intake, line-by-line approvals on the customer's phone, parts booked to the job, POS, payroll and AI."),
 "pricing": ("pricing/", "Repair Shop Software Pricing: Plans from $29 a Month | Teckli", "Teckli pricing: Solo $29, Shop $69 and Pro $129 a month. Add locations from $49. 14-day free trial of every Pro feature, no card, no contract."),
 "about": ("about/", "About Teckli | Repair Shop Software Built for the Bench", "Why we build Teckli: repair shop software that earns the trust customers give a repair shop. No contracts, prices on the page, your data always yours."),
 "industries": ("industries/", "Repair Shop Software for Every Trade | Teckli", "One system for phones, vehicles, appliances, small engines, boats, tailoring and watches. Repair trades get their own check-in fields. From $29/mo."),
 "switching": ("switching/", "Switch Repair Shop Software, Free Data Move | Teckli", "Send an export from your current system or spreadsheets. We bring customers, devices and stock across, free on every plan. Take your first job today."),
 "phone-repair": ("phone-repair-software/", "Phone & Computer Repair Software | Teckli", "Cell phone, tablet and computer repair shop software. IMEI or serial at check-in, customer approvals by phone and POS from $29/mo. AI estimates on Pro."),
 "auto-repair": ("auto-repair-shop-software/", "Auto Repair Shop Software for Cars, Trucks & RVs | Teckli", "Auto repair shop software for cars, trucks, RVs and bikes. VIN check-in and digital approvals by text from $29/mo. AI estimates and payroll on Pro."),
 "appliance-repair": ("appliance-repair-software/", "Appliance Repair Software for Repair Shops | Teckli", "Appliance repair software for washers, dryers, fridges and ovens. Serial numbers on file, customer approvals by phone and online booking from $29/mo."),
 "small-engine-repair": ("small-engine-repair-software/", "Small Engine & Power Tool Repair Software | Teckli", "Repair shop software for small engines and power tools: mowers, saws, generators and cordless tools. Intake, estimates, approvals, parts and POS."),
 "marine-repair": ("marine-repair-software/", "Marine Service & Boat Repair Software | Teckli", "Marine service software for boatyards and outboard shops. Hull ID and engine serial at check-in, customer approvals by phone, parts and payroll."),
 "general-repair": ("tailor-and-watch-repair-software/", "Tailoring, Watch & Jewelry Repair Software | Teckli", "Software for tailors, watchmakers and jewelers. Due dates, photos, customer approvals by phone, online booking and POS in one place. From $29/mo."),
}

# One sample job per trade. The phone story, the work order and the dashboard all read from here, so they always agree.
# size: how big the sample shop is next to the phone shop. types: name, share of job sales, parts cost, labor cost.
def _job(shop, many, item, a, what, brought, who, lines, fitted, shots, parts, tasks, size, up, types):
    return dict(shop=shop, many=many, item=item, a=a, what=what, brought=brought, who=who, lines=lines, fitted=fitted, shots=shots, parts=parts, tasks=tasks, size=size, up=up, types=types)


SAMPLE = {
 "phone": _job("phone shop", "phones", "iPhone 14 Pro", "an iPhone 14 Pro", "phone", "dropped off", "Alex", [("Diagnostic and clean", 114), ("Charging port", 89), ("Display assembly", 279)], "Display assembly fitted",
  [("repair-lab-1-600", "Phone opened at check-in"), ("bench-hero-960", "Water damage on the board"), ("iphone-mat-600", "Parts laid out on the bench")], [("Display assembly", "Received"), ("Charging port flex", "From stock")],
  ["Order the display assembly", "Test charge and display", "Call Chris about the screen color", "Photo of the finished repair"], 1, 12,
  [("Screens", .36, .42, .17), ("Charging ports", .16, .13, .26), ("Batteries", .17, .31, .18), ("Computers", .15, .3, .24), ("Back glass", .1, .28, .27), ("Water damage", .06, .12, .4)]),
 "car": _job("garage", "cars", "2019 Honda CR-V", "a 2019 Honda CR-V", "car", "dropped off", "Jordan", [("Brake inspection", 45), ("Front pads and rotors", 289), ("Caliper service", 95)], "New front pads fitted",
  [("car-wheel-540", "Front brake apart at check-in"), ("car-hood-540", "Under the hood"), ("mechanic-stool-600", "A mechanic at the front wheel")], [("Front pads and rotors", "Received"), ("Caliper slide kit", "From stock")],
  ["Order pads and rotors", "Road test after the repair", "Call Chris about the rear pads", "Photo of the new brakes"], 1.6, 9,
  [("Brakes", .29, .36, .2), ("Suspension", .2, .4, .22), ("Diagnostics", .1, .04, .38), ("Tires", .17, .62, .1), ("Oil service", .12, .34, .2), ("Batteries and electrical", .12, .44, .16)]),
 "washer": _job("appliance shop", "appliances", "Front-load washer", "a front-load washer", "washer", "dropped off", "Alex", [("Washer diagnostic", 60), ("Drain pump", 92), ("Shock absorbers, pair", 68)], "New drain pump fitted",
  [("washer-drum-540", "The washer's drum and door"), ("washer-panel-540", "The washer's control panel"), ("washer-600", "The washer at check-in")], [("Drain pump", "Received"), ("Shock absorbers", "From stock")],
  ["Order the drain pump", "Run a full spin cycle", "Call Chris about the door seal", "Photo of the serial plate"], .8, 11,
  [("Washers", .3, .3, .24), ("Fridges", .24, .36, .22), ("Dryers", .17, .2, .25), ("Dishwashers", .12, .3, .27), ("Ovens and ranges", .1, .33, .22), ("Freezers", .07, .38, .24)]),
 "engine": _job("small engine shop", "machines", "Portable generator", "a portable generator", "generator", "dropped off", "Sam", [("Engine diagnostic", 45), ("Carburetor clean", 75), ("Plug, filter and oil", 64)], "Carburetor cleaned and back on",
  [("engine-carb-540", "The generator's air cleaner and engine"), ("engine-tank-540", "The generator's fuel tank"), ("generator-yard-600", "The generator at check-in")], [("Carburetor kit", "Received"), ("Spark plug and filter", "From stock")],
  ["Order the carburetor kit", "Run it under load for 20 minutes", "Call Chris about the pull cord", "Write down the engine hours"], .6, 14,
  [("Mowers", .33, .28, .27), ("Generators", .2, .25, .26), ("Chainsaws", .15, .22, .27), ("Trimmers and blowers", .13, .24, .32), ("Snow blowers", .11, .3, .25), ("Cordless tools", .08, .42, .22)]),
 "boat": _job("boatyard", "boats", "19 ft center console", "a 19 ft center console", "boat", "brought in", "Alex", [("Engine diagnostic", 120), ("Fuel system service", 185), ("Filter and spark plugs", 112)], "Fuel system cleaned",
  [("boat-motor-540", "The outboard with its cover off"), ("boat-hull-540", "Fuel tanks and lines in the boat"), ("boat-engine-600", "A mechanic at the outboard")], [("Water separator", "Received"), ("Spark plugs", "From stock")],
  ["Order the water separator", "Water test at idle and in gear", "Call Chris about the lower unit", "Photo of the hull at haul-out"], 2, 8,
  [("Outboards", .38, .33, .23), ("Winterizing", .18, .12, .3), ("Fuel systems", .14, .24, .26), ("Gelcoat and hull", .13, .2, .36), ("Electrical", .1, .35, .24), ("Trailers", .07, .4, .2)]),
 "suit": _job("tailor", "garments", "Two-piece suit", "a two-piece suit", "suit", "dropped off", "Jordan", [("Take in jacket sides", 45), ("Shorten sleeves", 40), ("Hem pants", 18)], "Sleeves shortened",
  [("suit-jacket-540", "The suit jacket at the fitting"), ("suit-cuff-540", "The sleeve and buttons up close"), ("tailor-fitting-1280", "A tailor measuring a customer")], [("Matching thread", "Received"), ("Hem tape", "From stock")],
  ["Order matching thread", "Press the jacket and pants", "Call Chris about the cuff length", "Photo of the finished suit"], .4, 10,
  [("Suits", .28, .04, .42), ("Wedding dresses", .25, .07, .45), ("Dresses", .16, .04, .43), ("Hems", .15, .02, .34), ("Coats", .09, .1, .43), ("Zippers", .07, .2, .36)]),
 "watch": _job("watch bench", "watches", "Steel wristwatch", "a steel wristwatch", "watch", "dropped off", "Sam", [("Movement service", 180), ("New crystal", 45), ("Gaskets and pressure test", 35)], "Movement serviced and back in",
  [("watch-movement-540", "The movement in its holder"), ("watch-parts-540", "Watch parts laid out on the bench"), ("watch-bench-1280", "The movement beside fine tweezers")], [("Crystal", "Received"), ("Gasket set", "From stock")],
  ["Order the crystal", "Time it for 24 hours", "Call Chris about the strap", "Photo of the finished watch"], .72, 13,
  [("Movement service", .38, .1, .42), ("Crystals", .17, .24, .26), ("Batteries", .16, .12, .2), ("Bracelets and straps", .13, .38, .18), ("Pressure tests", .09, .08, .32), ("Crowns and stems", .07, .26, .36)]),
}
TRADE_JOB = {"phone-repair": "phone", "auto-repair": "car", "appliance-repair": "washer", "small-engine-repair": "engine", "marine-repair": "boat", "general-repair": "suit"}
WO = {"phone": "WO-1042", "car": "WO-1047", "washer": "WO-1063", "engine": "WO-1051", "boat": "WO-1056", "suit": "WO-1060", "watch": "WO-1058"}
