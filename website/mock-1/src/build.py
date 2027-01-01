"""Builds the Mock 1 pages from src/ into website/mock-1/*.html. Run: python3 src/build.py"""
import html
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import content as C  # noqa: E402

A = "../assets/"
SITE = "https://tekly.app/"
LIVE = False  # True only when the owner approves: lets search engines in and points each page at its live address
e = lambda s: html.escape(s, quote=False)
q = lambda s: html.escape(s)
read = lambda p: open(os.path.join(HERE, p), encoding="utf-8").read()
svg = lambda i, c="": f'<svg{f" class={c}" if c else ""} aria-hidden="true"><use href="#{i}"/></svg>'
ARR, CHECK = svg("arr", "arr"), svg("check")
SIZES = {"repair-lab-2-960": (960, 640), "mechanic-stool-960": (960, 640), "washer-960": (960, 640), "generator-red-960": (960, 640), "boat-engine-960": (960, 640), "tailor-fitting-1280": (1280, 1920), "workshop-garage-960": (960, 640), "tools-wall-960": (960, 640)}
TRY = f'<button class="btn btn-solid btn-lg" type="button" data-live="sign-up">Start free trial {ARR}</button>'
DEMO = '<button class="btn btn-line btn-lg" type="button" data-demo>Book a demo</button>'


def src(n):
    return ("photos/" if n.startswith("washer") else A + "photos/") + n + ".webp"


def img(n, alt="", pos="", lazy=True):
    w, h = SIZES.get(n, (600, 400) if n.endswith("600") else (1280, 1920 if "tailor" in n else 853))
    return f'<img src="{src(n)}" alt="{q(alt)}" width="{w}" height="{h}"' + (f' style="object-position:{pos}"' if pos else "") + (' loading="lazy"' if lazy else "") + ">"


def header(cur):
    on = lambda f: ' aria-current="page"' if f == cur else ""
    rows = "".join(f'<li><a href="{s}.html"{on(s)}>{img(p)}<span><b>{e(n)}</b><em>{e(a)}</em></span></a></li>' for n, s, p, a in C.NAV)
    ind = ' data-on' if cur == "industries" or cur in C.TRADES else ""
    return f'''<header class="hdr" id="top">
  <div class="hdr-in">
    <a href="index.html" class="wordmark" aria-label="Teckli home"><svg viewBox="0 0 3640 1040" aria-hidden="true"><use href="#logo-ink"/></svg></a>
    <nav class="nav" id="nav" aria-label="Primary">
      <ul>
        <li><a href="product.html"{on("product")}>Product</a></li>
        <li class="has"><button type="button" class="sub-b" aria-expanded="false" aria-controls="indMenu"{ind}>Industries <svg class="chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.500 4.500L6 8l3.500-3.500"/></svg></button>
          <div class="mega" id="indMenu"><ul>{rows}</ul><p><a class="link" href="industries.html">All industries {ARR}</a></p></div></li>
        <li><a href="switching.html"{on("switching")}>Switching</a></li>
        <li><a href="about.html"{on("about")}>About</a></li>
        <li class="m-only"><a href="pricing.html"{on("pricing")}>Pricing</a></li>
        <li class="m-only"><button type="button" data-live="sign-in">Sign in</button></li>
        <li class="m-only"><button type="button" data-demo>Book a demo</button></li>
      </ul>
    </nav>
    <div class="hdr-right">
      <a class="plain" href="pricing.html"{on("pricing")}>Pricing</a>
      <button class="plain" type="button" data-live="sign-in">Sign in</button>
      <button class="btn btn-line btn-sm d-only" type="button" data-demo>Book a demo</button>
      <button class="btn btn-solid btn-sm" type="button" data-live="sign-up">Start free trial {ARR}</button>
      <button class="menu" id="menuBtn" type="button" aria-label="Menu" aria-controls="nav" aria-expanded="false"><i></i><i></i></button>
    </div>
  </div>
</header>
'''


def footer():
    t = read("footer.html").replace("{{A}}", A)
    links = "".join(f'<li><a href="{s}.html">{e(n)}</a></li>' for n, s, _, _ in C.NAV)
    cols = f'''<div><p class="foot-h">Product</p><ul><li><a href="product.html">Product tour</a></li><li><a href="pricing.html">Pricing</a></li><li><a href="switching.html">Switching to Teckli</a></li><li><a href="../changelog/">What's new</a></li></ul></div>
      <div><p class="foot-h">Industries</p><ul>{links}</ul></div>
      <div><p class="foot-h">Resources</p><ul><li><a href="../compare/">Compare Teckli</a></li><li><a href="../guides/choose-repair-shop-software/">How to choose</a></li><li><a href="pricing.html#faq">Questions</a></li></ul></div>
      <div><p class="foot-h">Company</p><ul><li><a href="about.html">About us</a></li><li><button type="button" data-demo>Book a demo</button></li><li><button type="button" data-live="sign-in">Sign in</button></li></ul></div>'''
    i, j = t.index('      <div><p class="foot-h">Product'), t.index('    <div class="legal">')
    t = t[:i] + "      " + cols + "\n    </div>\n" + t[j:]
    t = t.replace('href="#top" class="wordmark" aria-label="Teckli, back to top"', 'href="index.html" class="wordmark" aria-label="Teckli home"')
    credit = read("washer-credit.html").strip() if os.path.exists(os.path.join(HERE, "washer-credit.html")) else ""
    return t.replace("<summary>Photo credits</summary><ul>", "<summary>Photo credits</summary><ul>" + credit)


def schema(name, title, desc, main):
    """Structured data, taken only from what the page itself shows."""
    url = SITE + C.SEO[name][0]
    org = {"@type": "Organization", "@id": SITE + "#org", "name": "Teckli", "url": SITE, "logo": SITE + "assets/icon-512.png", "email": "hello@tekly.app"}
    g = [org, {"@type": "WebSite", "@id": SITE + "#website", "name": "Teckli", "url": SITE, "publisher": {"@id": SITE + "#org"}},
         {"@type": "WebPage", "@id": url + "#page", "url": url, "name": title, "description": desc, "inLanguage": "en", "isPartOf": {"@id": SITE + "#website"}}]
    if name in ("index", "pricing") or name in C.TRADES:
        offers = [{"@type": "Offer", "name": n, "price": p, "priceCurrency": "USD", "url": SITE + "pricing/", "priceSpecification": {"@type": "UnitPriceSpecification", "price": p, "priceCurrency": "USD", "unitCode": "MON"}} for n, p in (("Solo", "29"), ("Shop", "69"), ("Pro", "129"))]
        g.append({"@type": "SoftwareApplication", "name": "Teckli", "applicationCategory": "BusinessApplication", "operatingSystem": "Web browser", "url": url, "description": desc, "publisher": {"@id": SITE + "#org"}, "offers": offers})
    if name != "index":
        trail = [("Teckli", SITE)] + ([("Industries", SITE + C.SEO["industries"][0])] if name in C.TRADES else []) + [(C.TRADES[name]["name"] if name in C.TRADES else name.capitalize(), url)]
        g.append({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u} for i, (n, u) in enumerate(trail)]})
    shown = re.sub(r"<template.*?</template>", "", main, flags=re.S)
    qa = re.findall(r"<details[^>]*><summary>(.*?)<svg.*?</summary><p>(.*?)</p></details>", shown, flags=re.S)
    if qa:
        g.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": html.unescape(a), "acceptedAnswer": {"@type": "Answer", "text": html.unescape(b)}} for a, b in qa]})
    return json.dumps({"@context": "https://schema.org", "@graph": g}, ensure_ascii=False).replace("</", "<\\/")


def page(name, main):
    path, title, desc = C.SEO[name]
    url = SITE + path
    og = "".join(f'<meta property="og:{k}" content="{q(v)}">\n' for k, v in (("type", "website"), ("site_name", "Teckli"), ("url", url), ("title", title), ("description", desc), ("image", SITE + "assets/og.jpg"), ("image:width", "1200"), ("image:height", "630")))
    robots = f'<meta name="robots" content="index, follow, max-image-preview:large">\n<link rel="canonical" href="{url}">' if LIVE else '<meta name="robots" content="noindex">'
    doc = f'''<!DOCTYPE html>
<html lang="en" data-assets="{A}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{robots}
<title>{e(title)}</title>
<meta name="description" content="{q(desc)}">
{og}<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{A}icon-32.png">
<link rel="preload" href="{A}fonts/geist-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="mock.css">
<script type="application/ld+json">{schema(name, title, desc, main)}</script>
</head>
<body class="p-{"trade" if name in C.TRADES else name}">
<a class="skip" href="#main">Skip to content</a>
{read("sprite.html")}
{header(name)}
<main id="main">
{main}
</main>

{footer()}
{read("dialog.html")}
<script src="mock.js"></script>
</body>
</html>
'''
    doc = doc.replace("{{A}}", A).replace("{{R}}", "")
    assert "{{" not in doc, re.search(r"\{\{\w+", doc)[0]
    open(os.path.join(OUT, name + ".html"), "w", encoding="utf-8").write(doc)


# ── pieces ─────────────────────────────────────────────────────────────

def qrows(items):
    return "".join(f'<details{" open" if i == 0 else ""}><summary>{e(a)}{svg("plus")}</summary><p>{e(b)}</p></details>' for i, (a, b) in enumerate(items))


def pitches():
    """What the home page says once a trade is picked. Kept in templates, so the page itself stays one clear page for search."""
    return "".join(f'<template data-pitch="{k}" data-h="{q(a)}|{q(b)}" data-s="{q(s)}" data-t="{q(t)}" data-l="{l}.html" data-n="{q(n)}">{qrows(fq + [C.COST, C.MOVE])}</template>\n' for k, (a, b, s, t, l, n, fq) in C.PITCH.items())


def faq(items, title="Common questions.", more=True):
    rows = qrows(items)
    link = f'<p class="lede">Something else? Book a demo and ask us anything, or <a class="inl" href="pricing.html#faq">read every question</a>.</p>' if more else '<p class="lede">Something else? Book a demo and ask us anything.</p>'
    return f'''<section class="sec" id="faq" aria-labelledby="faqTitle">
  <div class="wrap qa">
    <div><h2 class="title" id="faqTitle">{e(title)}</h2>{link}<button class="btn btn-line" type="button" data-demo>Book a demo</button></div>
    <div class="faq">{rows}</div>
  </div>
</section>
'''


def end(title="See your own business on Teckli.", item=None):
    card = f'''<div class="win tr" id="tracker" data-item="{q(item)}">
      <div class="win-top"><b>What your customer sees</b><span class="tag">Sample data</span></div>
      <div class="scr-b">
        <p class="tr-h">Your {e(item)} is ready for pickup.</p>
        <ol class="tl"><li class="ok"><b>Checked in</b><span>Mon 9:12 am, with photos</span></li><li class="ok"><b>You approved the estimate</b><span>Mon 12:05 pm, signed</span></li><li class="ok"><b>Parts arrived</b><span>Tue 2:14 pm</span></li><li class="now"><b>Ready for pickup</b><span>Open until 6:00 pm today</span></li></ol>
      </div>
    </div>''' if item else ""
    return f'''<section class="end{"" if item else " solo"}" id="start" aria-labelledby="startTitle">
  <div class="wrap end-in">
    <div>
      <h2 class="big" id="startTitle">{e(title)}</h2>
      <p class="lede">14 days of every Pro feature, AI included. No credit card. Or book a 30-minute demo and we'll set your business up live.</p>
      <div class="ctas">{TRY}{DEMO}</div>
    </div>
    {card}
  </div>
</section>
'''


def phead(title, lede, right="", eyebrow="", ctas=True, cls=""):
    eb = f'<p class="eyebrow">{eyebrow}</p>' if eyebrow else ""
    return f'''<section class="phead {cls}" aria-labelledby="pTitle">
  <div class="wrap phead-in">
    <div class="phead-c">{eb}<h1 class="title" id="pTitle">{title}</h1><p class="lede">{e(lede)}</p>{f'<div class="ctas">{TRY}{DEMO}</div><p class="fine"><span>No card needed</span><i class="sep" aria-hidden="true"></i><span>From $29 a month</span></p>' if ctas else ""}</div>
    {right}
  </div>
</section>
'''


POS = {"phone-repair": "28% 50%", "auto-repair": "62% 50%", "small-engine-repair": "52% 50%", "marine-repair": "50% 35%", "general-repair": "50% 62%"}


def trades(skip=None, lead=True):
    li = "".join(f'<li><a href="{s}.html">{img(C.TRADES[s]["pic"], C.TRADES[s]["alt"], POS.get(s, ""))}<h3>{e(n)}</h3><p class="asks">{"<b>Starts from</b> a general template" if s == "general-repair" else "<b>Asks for</b> " + e(a[0] + a[1:] if a[:2].isupper() else a[0].lower() + a[1:])}</p></a></li>' for n, s, _, a in C.NAV if s != skip)
    if skip:
        return f'<section class="sec" aria-labelledby="otherTitle"><div class="wrap"><div class="head"><h2 class="title" id="otherTitle">We cover other benches too.</h2></div><ul class="trades five-up">{li}</ul></div></section>\n'
    h2 = f'''<h2 class="big mid" id="indTitle">Built for whatever <span class="faces" aria-hidden="true">{img("iphone-mat-600")}{img("boat-engine-600")}{img("bowling-balls-1280")}</span> comes through your&nbsp;door.</h2>
    <p class="lede mid">Repair trades get their own <span class="nw">check-in</span> fields. Everyone else starts from a general template.</p>''' if lead else '<h2 class="title" id="indTitle">Open the page for your trade.</h2>'
    return f'''<section class="sec" id="industries" aria-labelledby="indTitle">
  <div class="wrap">
    {h2}
    <ul class="trades six">{li}</ul>
  </div>
</section>
'''


MOVE = '''<div class="movein win" role="img" aria-label="Sample: three exported files become 1,284 customers, 2,310 devices and 642 stock items in Teckli">
  <div class="mv-from"><p class="pc-k">Your old system</p>
    <div class="mv-f"><i>CSV</i><b>customers</b></div><div class="mv-f"><i>XLS</i><b>devices</b></div><div class="mv-f"><i>CSV</i><b>stock</b></div></div>
  <div class="mv-to"><div class="win-top"><b>Teckli</b><span class="tag">Sample data</span></div>
    <div class="mv-r on"><span>Customers</span><b data-n="1284">1,284</b></div><div class="mv-r on"><span>Devices and history</span><b data-n="2310">2,310</b></div><div class="mv-r on"><span>Stock items</span><b data-n="642">642</b></div>
    <div class="mv-p"><i></i></div></div>
</div>'''


def switching_home():
    return f'''<section class="sec sky" id="switch" aria-labelledby="swTitle">
  <div class="wrap two-col">
    <div class="copy"><h2 class="title" id="swTitle">Switching is the easy part.</h2>
      <p class="lede">Coming from another system, a spreadsheet or paper? Send us an export and we bring your customers, devices and stock across, free on every plan.</p>
      <ul class="ticks"><li>{CHECK}Take your first job the day you sign up</li><li>{CHECK}No setup fee and no contract</li><li>{CHECK}Your lists and reports export to CSV or Excel, any time</li></ul>
      <p><a class="link" href="switching.html">How switching works {ARR}</a></p></div>
    {MOVE}
  </div>
</section>
'''


def strip():
    items = "".join(f'<li><a href="{s}.html">{img(p, lazy=False)}{e(n)}</a></li>' for n, s, p in [
        ("Phones", "phone-repair", "iphone-mat-600"), ("Washers and dryers", "appliance-repair", "washer-600"), ("Cars and trucks", "auto-repair", "mechanic-stool-600"), ("Boats", "marine-repair", "boat-engine-600"), ("Suits and dresses", "general-repair", "tailor-fitting-1280"),
        ("Generators and mowers", "small-engine-repair", "generator-yard-600"), ("Watches", "general-repair", "watch-bench-1280"), ("Motorcycles", "auto-repair", "motorcycle-600"), ("Power tools", "small-engine-repair", "tools-wall-600"), ("Jewelry", "general-repair", "gem-setting-1280"), ("Bowling balls", "general-repair", "bowling-balls-1280")])
    return f'''<section class="strip" aria-labelledby="stripTitle"><h2 class="strip-h" id="stripTitle">One place for every kind of repair</h2><div class="strip-v"><ul class="strip-t">{items}</ul></div></section>
'''


def both():
    steps = [("Checked in", "A text with a tracking link"), ("Approves the estimate", "Each line, then a signature"), ("Watches it move", "No need to call and ask"), ("Ready", "The moment it's done"), ("Paid", "At the counter, receipt by text")]
    bs = "".join(f'<button type="button" aria-pressed="{"true" if i == 0 else "false"}"><b>{e(a)}</b><em>{e(b)}</em></button>' for i, (a, b) in enumerate(steps))
    log = [("Chris dropped off an iPhone 14 Pro", "Alex, 9:12 am"), ("Estimate sent by text", "Jordan, 12:02 pm"), ("Approved, $482. Work started", "Signed by Chris, 12:05 pm"), ("Ready for pickup. Chris told", "Alex, Tue 3:40 pm"), ("Payment recorded, $482.00", "Sam, Tue 5:12 pm")]
    lg = "".join(f'<li class="ok"><b>{e(a)}</b><span>{e(b)}</span></li>' for a, b in log)
    line = lambda n, v: f'<li class="on"><i>{CHECK}</i>{n}<b>{v}</b></li>'
    bar = lambda n: '<p class="cs-m">' + "".join(f'<i{" class=on" if i < n else ""}></i>' for i in range(4)) + "</p>"
    scr = [
        '<p class="cs-day">Today 9:12 am</p><p class="bub out">Hi Chris, we have your iPhone 14 Pro. Follow it here any time.</p><p class="cs-link"><b>Your repair at Main Street Co.</b><em>Work order WO-1042</em></p><p class="bub in">Great, thanks!</p>',
        f'<p class="ph-shop">Main Street Co.</p><p class="ph-t">Your estimate</p><ul class="cs-l">{line("Diagnostic and clean", "$114")}{line("Charging port", "$89")}{line("Display assembly", "$279")}</ul><p class="cs-sum">Total<b>$482</b></p><p class="cs-b">Approved and signed</p>',
        f'<p class="ph-shop">Main Street Co.</p><p class="ph-t">Alex is working on your phone.</p>{bar(3)}<div class="cs-pic">{img("repair-lab-1-600")}</div><p class="cs-n"><b>Display assembly fitted</b><em>Photo added 2:14 pm</em></p>',
        '<p class="cs-day">Tuesday 3:40 pm</p><p class="bub out">Your iPhone 14 Pro is ready. We\'re open until 6:00 pm.</p><p class="bub in">On my way.</p><p class="cs-link"><b>Ready for pickup</b><em>Main Street Co., $482.00 to pay</em></p>',
        f'<div class="cs-ok">{CHECK}</div><p class="ph-t c">Paid $482.00</p><p class="cs-c">Thanks, Chris. Your receipt and repair history stay on your link.</p><ul class="cs-l r"><li>Card<b>$482.00</b></li><li>Work order<b>WO-1042</b></li></ul>']
    cs = "".join(f'<div class="cs{" msg" if i in (0, 3) else ""}"{"" if i == 0 else " hidden"}>{s}</div>' for i, s in enumerate(scr))
    return f'''<section class="sec" id="both" aria-labelledby="bothTitle">
  <div class="wrap">
    <div class="head"><h2 class="title" id="bothTitle">One job, seen from both sides of the counter.</h2><p class="lede">Your customer follows along on their phone. Your team sees every answer on the work order.</p></div>
    <div class="both">
      <div class="bs" role="group" aria-label="Steps of the job">{bs}</div>
      <div class="bothp"><div class="ph"><div class="ph-s">{cs}</div></div></div>
      <div class="win bothl"><div class="win-top"><b>WO-1042</b><i class="st" id="bothSt" data-s="new">New</i></div><ol class="blog">{lg}</ol><p class="cap">Sample data</p></div>
    </div>
  </div>
</section>
'''


def tchips():
    t = [("phone", "Phones"), ("car", "Cars"), ("washer", "Appliances"), ("engine", "Small engines"), ("boat", "Boats"), ("suit", "Tailoring"), ("watch", "Watches")]
    return "".join(f'<button type="button" class="tchip" data-trade="{k}" aria-pressed="{"true" if i == 0 else "false"}"><svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="9"/><path d="M6 10.300l2.700 2.700L14 7.500"/></svg>{n}</button>' for i, (k, n) in enumerate(t))


def sec(name):
    t = read(f"sections/{name}.html")
    return t


def trade(slug):
    t = C.TRADES[slug]
    item, wo = t["job"]
    nb = item.replace(" ", "\u00a0") if len(item) < 16 else item
    fields = "".join(f'<div{" class=full" if k == "Customer says" else ""}><dt>{e(k)}</dt><dd>{e(v)}</dd></div>' for k, v in t["fields"])
    names = [("new", "New", "Check in"), ("diag", "Estimate", "Estimate"), ("done", "Approved", "Approval"), ("parts", "Waiting parts", "Parts"), ("ready", "Ready", "Pickup and pay")]
    five = "".join(f'<li><i class="st" data-s="{s}">{l}</i><h3>{h}</h3><p>{e(x)}</p></li>' for (s, l, h), x in zip(names, t["steps"]))
    feats = "".join(f'<li><h3>{e(f[0])}{f" <span class=tag>{f[2]}</span>" if len(f) > 2 else ""}</h3><p>{e(f[1])}</p></li>' for f in t["feats"])
    who = "".join(f"<li>{CHECK}{e(w)}</li>" for w in t["who"])
    right = f'''<div class="phead-pic">{img(t["pic"], t["alt"], t["pos"], lazy=False)}<div class="th-job"><div><b>{e(item)}</b><em data-id="{wo}">{wo}, ready for pickup</em></div><i class="st" data-s="ready">Ready</i></div><span class="tag">Sample job</span></div>'''
    tpl = "the general template" if t["tpl"] == "general" else f'the {t["tpl"]} template'
    ttl = "The details that matter, from the first minute." if t["tpl"] == "general" else "It asks for exactly what your trade needs."
    note = "It keeps the item, its brand, model and serial number, and its history." if slug == "appliance-repair" else "Nothing is missing when the job reaches the bench."
    page(slug, phead(e(t["h1"]), t["lede"], right, '<a href="industries.html">Industries</a>', cls="t") + f'''<section class="sec grey" aria-labelledby="inTitle">
  <div class="wrap two-col">
    <div class="copy"><h2 class="title" id="inTitle">{ttl}</h2><p class="lede">Check-in starts from {e(tpl)}. {note}</p><ul class="who ticks">{who}</ul></div>
    <div class="win intakew"><div class="win-top"><b>New job</b><span class="tag">Sample data</span></div><dl class="kv intake">{fields}</dl><p class="intake-f"><span class="ubtn">Create job</span></p></div>
  </div>
</section>
<section class="sec" aria-labelledby="fiveTitle">
  <div class="wrap"><div class="head"><h2 class="title" id="fiveTitle">From check-in to paid.</h2></div><ol class="five">{five}</ol></div>
</section>
<section class="sec tight" aria-labelledby="fTitle">
  <div class="wrap two-col top"><div><h2 class="title stick" id="fTitle">What you get at the bench.</h2></div><ul class="feats">{feats}</ul></div>
</section>
''' + faq(t["faq"] + [C.COST, C.MOVE], f'{"Good questions" if slug == "general-repair" else t["name"] + ", answered"}.') + trades(skip=slug) + end(item=nb[0].lower() + nb[1:] if nb[0].isupper() else nb))


# ── pages ──────────────────────────────────────────────────────────────

def table():
    cell = lambda v: f'<td>{CHECK}<span class="vh">Included</span></td>' if v == 1 else '<td class="no"><span class="vh">Not included</span></td>' if v in (0, "") else f"<td>{e(v)}</td>"
    rows = "".join(f'<tr><th scope="row">{e(r[0])}</th>{"".join(cell(v) for v in r[1:])}</tr>' for r in C.TABLE)
    return f'''<section class="sec tight" id="compare" aria-labelledby="cmpTitle"><div class="wrap"><div class="head"><h2 class="title" id="cmpTitle">What's in each plan.</h2></div>
<div class="wt"><table><thead><tr><th scope="col"><span class="vh">Feature</span></th><th scope="col">Solo<em>$29</em></th><th scope="col">Shop<em>$69</em></th><th scope="col">Pro<em>$129</em></th></tr></thead><tbody>{rows}</tbody></table></div></div></section>
'''


def calc():
    step = lambda k, lab, n, one: f'<div class="cstep"><p>{lab}</p><div><button type="button" data-step="{k}-1" aria-label="Fewer">{svg("minus")}</button><output><b id="c{k.upper()}">{n}</b> <span id="c{k.upper()}n">{one}</span></output><button type="button" data-step="{k}+1" aria-label="More">{svg("plus")}</button></div></div>'
    row = lambda n, v, note, c="": f'<div class="cr{c}"><h3>{n}</h3><p>{note}</p><b>{v}</b></div>'
    return f'''<section class="sec tight" aria-labelledby="calcTitle"><div class="wrap"><div class="calc" id="calc">
  <div><h2 class="title" id="calcTitle">Work out your price.</h2><p class="lede">Count the people who will sign in, and your locations.</p>{step("p", "Team", 4, "people")}{step("l", "Shops", 1, "location")}</div>
  <div class="crs" aria-live="polite">{row("Solo", "Too small", "Up to 2 people, 1 location", " off")}{row("Shop", "$69", "4 people included")}{row("Pro", "$129", "8 people included")}<p class="cap">Per month, billed monthly. Yearly billing gets 2 months free.</p></div>
</div></div></section>
'''


def main():
    home = sec("hero").replace("{{TCHIPS}}", tchips()) + strip() + both() + sec("pieces") + sec("reports") + trades() + switching_home() + faq(C.FAQ) + end() + pitches()
    page("index", home)

    ai = "".join(f'<li><h3>{e(n)} <span class="tag">{p}</span></h3><p>{e(d)}</p></li>' for n, p, d in C.AI)
    draft = f'''<section class="sec sky" aria-labelledby="aiTitle"><div class="wrap two-col">
  <div class="copy"><h2 class="title" id="aiTitle">AI writes the first draft. Your team sends it.</h2><p class="lede">It is built into the screens you already use, and it never messages a customer on its own.</p><ul class="feats one">{ai}</ul></div>
  <div class="win draft"><div class="win-top"><b>Draft estimate, WO-1047</b><span class="tag">Sample data</span></div><div class="dr-b"><p class="pc-k">Customer says</p><p class="said"><q>Grinding when I brake, and it pulls left.</q></p><p class="pc-k">Draft lines</p><ul><li data-v="45">Brake inspection<b>$45.00</b></li><li data-v="289">Front pads and rotors<b>$289.00</b></li><li data-v="95">Caliper service<b>$95.00</b></li></ul><p class="dr-t">Total to check<b>$429.00</b></p></div></div>
</div></section>
'''
    safe = "".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in C.SAFE)
    wo = "".join(f'<tr><th scope="row">{e(a)}</th><td>{CHECK}{e(b)}</td><td>{e(c)}</td></tr>' for a, b, c in C.WITHOUT)
    more = f'''<section class="sec" aria-labelledby="woTitle"><div class="wrap"><div class="head"><h2 class="title" id="woTitle">What usually ends up on sticky notes.</h2></div><div class="wt w3"><table><thead><tr><th scope="col"><span class="vh">Task</span></th><th scope="col">With Teckli</th><th scope="col">Without</th></tr></thead><tbody>{wo}</tbody></table></div></div></section>
<section class="sec grey" id="security" aria-labelledby="safeTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="safeTitle">You decide who can refund, discount or see passcodes.</h2></div><ul class="feats one safe">{safe}</ul></div></section>
'''
    tour = re.sub(r'\s*<p class="after">.*?</p>', "", sec("tour"), flags=re.S)
    page("product", phead("Everything between “it's broken” and “all done”.", "Intake, estimates, approvals, parts, people and payments, on one screen your whole shop can read.", cls="wide") + sec("flow") + sec("app") + sec("problems") + sec("day") + draft + sec("reports") + tour + more + end(item="iPhone\u00a014\u00a0Pro"))

    pr = sec("pricing").replace('<div class="plans" id="plans">', '<h2 class="vh">Plans</h2><div class="plans" id="plans">').replace('<h2 class="title" id="priceTitle">Three plans, from $29 a month.</h2>', '<h1 class="title" id="priceTitle">Three plans, from $29 a month.</h1>')
    page("pricing", pr + calc() + table() + faq(C.FAQ + C.FAQ_MORE, "Every question, answered.", more=False) + end())

    steps = [("Send us what you have", "An export from your current system, or the spreadsheets you keep. If you work on paper, start with your next job."), ("We bring it across", "Customers, devices and stock, as part of getting you started. It's free on every plan."), ("Take your first job", "You don't have to wait for the move. Sign up and check in a job the same day.")]
    st = "".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in steps)
    comp = "".join(f'<li><a href="../compare/teckli-vs-{s}/"><b>Teckli and {n}</b>{ARR}</a></li>' for n, s in [("RepairDesk", "repairdesk"), ("RepairShopr", "repairshopr"), ("Shopmonkey", "shopmonkey"), ("Tekmetric", "tekmetric"), ("Orderry", "orderry")])
    page("switching", phead("Switching is the easy part.", "Coming from another system, a spreadsheet or paper? Bring your records with you, and take your first job the day you sign up.", MOVE) + f'''<section class="sec" aria-labelledby="sTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="sTitle">What happens, in order.</h2></div><ol class="feats one steps">{st}</ol></div></section>
<section class="sec grey" aria-labelledby="dTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="dTitle">What a demo looks like.</h2><p class="lede">Thirty minutes, on your own business.</p></div><ol class="mins"><li><b class="mono">0:00</b><div><h3>We set your business up live</h3><p>Your trade, your services and your prices.</p></div></li><li><b class="mono">10:00</b><div><h3>One job, from intake to paid</h3><p>You see every screen your team will use.</p></div></li><li><b class="mono">20:00</b><div><h3>Your data, the price and your questions</h3><p>How your records move, and which plan fits.</p></div></li></ol></div></section>
<section class="sec" aria-labelledby="cTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="cTitle">Comparing systems?</h2><p class="lede">Side by side, with plans and prices.</p></div><ul class="links">{comp}</ul></div></section>
''' + faq([C.FAQ[2], C.FAQ[4], C.FAQ[3], C.FAQ_MORE[3]]) + end())

    ab = "".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in C.ABOUT)
    page("about", phead("Software for people who fix things.", "Teckli is built by a small team. Write to us and a person writes back.", f'<div class="phead-pic">{img("workshop-garage-960", "A workshop with tools along the wall", lazy=False)}</div>', ctas=False) + f'''<section class="sec" aria-labelledby="abTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="abTitle">What we hold ourselves to.</h2></div><ul class="feats">{ab}</ul></div></section>
''' + end())

    multi = '''<section class="sec grey" id="locations" aria-labelledby="mTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="mTitle">More than one shop? One login.</h2><p class="lede">Shop is $49 and Pro is $79 a month for each extra location. Your account uses one trade template everywhere.</p></div><ul class="feats"><li><h3>One customer list</h3><p>A repeat customer is known at every counter.</p></li><li><h3>A team that travels</h3><p>Shop's 4 and Pro's 8 team members are shared across your locations.</p></li><li><h3>Stock per site</h3><p>Each location keeps its own stock and bins. Pro moves stock between them.</p></li><li><h3>Numbers for each location</h3><p>Profit per job, per technician and per location, with roles that limit who sees what.</p></li></ul></div></section>
'''
    door = sec("door").replace('<h2 class="title" id="doorTitle">', '<h1 class="title" id="doorTitle">').replace("your&nbsp;door?</h2>", "your&nbsp;door?</h1>")
    wash = f'<button type="button" class="chip" data-job="washer" aria-pressed="false">{img("washer-600", lazy=False)}Appliances</button>\n        '
    i = door.index('<button type="button" class="chip" data-job="boat"')
    door = door[:i] + wash + door[i:]
    i = door.index('<button type="button" class="bl-r" data-job="engine"')
    door = door[:i] + '<button type="button" class="bl-r" data-job="washer" aria-pressed="false"><span><b>Front-load washer</b><em>WO-1063</em></span><i class="st" data-s="new">New</i></button>\n            ' + door[i:]
    page("industries", door.replace("<span>6 jobs</span>", "<span>7 jobs</span>") + trades(lead=False) + multi + end())

    for s in C.TRADES:
        trade(s)


main()
print("built", len([f for f in os.listdir(OUT) if f.endswith(".html")]) - 1, "pages")
