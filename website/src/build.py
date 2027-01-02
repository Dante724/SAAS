"""Builds every page of the website from src/. Run from the repo root: python3 website/src/build.py"""
import html, datetime, hashlib, sys
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import content as C
import support  # noqa: E402

VER = {k: hashlib.sha1(open(os.path.join(HERE, "teckli." + k), "rb").read()).hexdigest()[:8] for k in ("css", "js")}  # so browsers fetch a changed file
_cfg = open(os.path.join(OUT, "site.config.js"), encoding="utf-8").read()
_url = lambda k: re.search(k + r': "([^"]+)"', _cfg)[1]
APP = {"signup": _url("appUrl") + _url("signUpPath"), "signin": _url("appUrl") + _url("signInPath")}
A = "/assets/"
SITE = "https://tekly.app/"
LIVE = True  # lets search engines in and points each page at its live address
e = lambda s: html.escape(s, quote=False)
q = lambda s: html.escape(s)
read = lambda p: open(os.path.join(HERE, p), encoding="utf-8").read()
svg = lambda i, c="": f'<svg{f" class={c}" if c else ""} aria-hidden="true"><use href="#{i}"/></svg>'
ARR, CHECK = svg("arr", "arr"), svg("check")
SIZES = {"repair-lab-2-960": (960, 640), "mechanic-stool-960": (960, 640), "washer-960": (960, 640), "generator-red-960": (960, 640), "boat-engine-960": (960, 640), "tailor-fitting-1280": (1280, 1920), "workshop-garage-960": (960, 640), "tools-wall-960": (960, 640)}
TRY = f'<button class="btn btn-solid btn-lg" type="button" data-live="sign-up">Start free trial {ARR}</button>'
DEMO = '<button class="btn btn-line btn-lg" type="button" data-demo>Book a demo</button>'


def src(n):
    return A + "photos/" + n + ".webp"


def img(n, alt="", pos="", lazy=True):
    w, h = SIZES.get(n, (540, 360) if n.endswith("540") else (600, 400) if n.endswith("600") else (1280, 1920 if "tailor" in n else 853))
    return f'<img src="{src(n)}" alt="{q(alt)}" width="{w}" height="{h}"' + (f' style="object-position:{pos}"' if pos else "") + (' loading="lazy"' if lazy else "") + ">"


def header(cur):
    on = lambda f: ' aria-current="page"' if f == cur else ""
    rows = "".join(f'<li><a href="{s}.html"{on(s)}>{img(p)}<span><b>{e(n)}</b><em>{e(a)}</em></span></a></li>' for n, s, p, a in C.NAV)
    ind = ' data-on' if cur == "industries" or cur in C.TRADES else ""
    return f'''<header class="hdr" id="top">
  <div class="hdr-in">
    <a href="index.html" class="wordmark" aria-label="Teckli home"><svg viewBox="0 0 4693 1040" aria-hidden="true"><use href="#logo-ink"/></svg></a>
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
    links = "".join(f'<li><a href="{s}.html">{e(n)}</a></li>' for n, s in [x[:2] for x in C.NAV[:5]] + [("Tailoring", "tailor"), ("Watches & jewelry", "watch-repair"), ("Everything else", "general-repair")])
    cols = f'''<div><p class="foot-h">Product</p><ul><li><a href="product.html">Product tour</a></li><li><a href="repair-shop-pos.html">Repair shop POS</a></li><li><a href="pricing.html">Pricing</a></li><li><a href="switching.html">Switching to Teckli</a></li><li><a href="multi-location.html">Several locations</a></li><li><a href="changelog.html">What's new</a></li></ul></div>
      <div><p class="foot-h">Industries</p><ul>{links}</ul></div>
      <div><p class="foot-h">Resources</p><ul><li><a href="repair-ticket.html">Free repair ticket</a></li><li><a href="repair-price.html">Repair price calculator</a></li><li><a href="compare.html">Compare Teckli</a></li><li><a href="guide.html">How to choose</a></li><li><a href="pricing.html#faq">Questions</a></li></ul></div>
      <div><p class="foot-h">Company</p><ul><li><a href="about.html">About us</a></li><li><button type="button" data-demo>Book a demo</button></li><li><button type="button" data-live="sign-in">Sign in</button></li><li><a href="uae.html">UAE</a></li><li><a href="uk.html">UK</a></li><li><a href="australia.html">Australia</a></li></ul></div>'''
    i, j = t.index('      <div><p class="foot-h">Product'), t.index('    <div class="legal">')
    t = t[:i] + "      " + cols + "\n    </div>\n" + t[j:]
    t = t.replace('href="#top" class="wordmark" aria-label="Teckli, back to top"', 'href="index.html" class="wordmark" aria-label="Teckli home"')
    credit = read("washer-credit.html").strip() if os.path.exists(os.path.join(HERE, "washer-credit.html")) else ""
    return t.replace("<summary>Photo credits</summary><ul>", "<summary>Photo credits</summary><ul>" + credit)


def schema(name, title, desc, main):
    """Structured data, taken only from what the page itself shows."""
    url = SITE + C.SEO[name][0]
    org = {"@type": "Organization", "@id": SITE + "#org", "name": "Teckli", "url": SITE, "logo": SITE + "assets/brand/teckli-icon-512.png", "email": "hello@tekly.app"}
    g = [org, {"@type": "WebSite", "@id": SITE + "#website", "name": "Teckli", "url": SITE, "publisher": {"@id": SITE + "#org"}},
         {"@type": "WebPage", "@id": url + "#page", "url": url, "name": title, "description": desc, "inLanguage": "en", "isPartOf": {"@id": SITE + "#website"}}]
    if name in ("index", "pricing", "repair-shop-pos") or name in C.TRADES or name in C.PLACES:
        offers = [{"@type": "Offer", "name": n, "price": p, "priceCurrency": "USD", "url": SITE + "pricing/", "priceSpecification": {"@type": "UnitPriceSpecification", "price": p, "priceCurrency": "USD", "unitCode": "MON"}} for n, p in (("Solo", "29"), ("Shop", "69"), ("Pro", "129"))]
        g.append({"@type": "SoftwareApplication", "name": "Teckli", "applicationCategory": "BusinessApplication", "operatingSystem": "Web browser", "url": url, "description": desc, "publisher": {"@id": SITE + "#org"}, "offers": offers})
    if name != "index":
        trail = [("Teckli", SITE)] + ([("Industries", SITE + C.SEO["industries"][0])] if name in C.TRADES else [("Compare", SITE + C.SEO["compare"][0])] if name.startswith("vs-") else []) + [(C.TRADES[name]["name"] if name in C.TRADES else {"repair-ticket": "Repair ticket template", "repair-price": "Repair price calculator", "repair-shop-pos": "Repair shop POS", **{k: v["name"] for k, v in C.PLACES.items()}, **support.CRUMB}.get(name, name.capitalize()), url)]
        g.append({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u} for i, (n, u) in enumerate(trail)]})
    shown = re.sub(r"<template.*?</template>", "", main, flags=re.S)
    qa = re.findall(r"<details[^>]*><summary>(.*?)<svg.*?</summary><p>(.*?)</p></details>", shown, flags=re.S)
    if qa:
        g.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": html.unescape(a), "acceptedAnswer": {"@type": "Answer", "text": html.unescape(b)}} for a, b in qa]})
    return json.dumps({"@context": "https://schema.org", "@graph": g}, ensure_ascii=False).replace("</", "<\\/")


def app_link(m):
    """Sign-up and sign-in are plain links to the app, so they work even if scripts don't load."""
    which = "signup" if m[2] == "sign-up" else "signin"
    return f'<a{m[1].replace(chr(32) + "type=" + chr(34) + "button" + chr(34), "")} href="{APP[which]}" data-app="{which}">{m[3]}</a>'


def page(name, main):
    path, title, desc = C.SEO[name]
    url = SITE + path
    og = "".join(f'<meta property="og:{k}" content="{q(v)}">\n' for k, v in (("type", "website"), ("site_name", "Teckli"), ("url", url), ("title", title), ("description", desc), ("image", SITE + "assets/brand/teckli-share-1200x630.jpg"), ("image:width", "1200"), ("image:height", "630")))
    robots = f'<meta name="robots" content="index, follow, max-image-preview:large">\n<link rel="canonical" href="{url}">' if LIVE else '<meta name="robots" content="noindex">'
    if LIVE and (name == "index" or name in C.PLACES):  # tells search which home page is for which country
        robots += "".join(f'\n<link rel="alternate" hreflang="{l}" href="{SITE}{C.SEO[n][0]}">' for l, n in (("x-default", "index"), ("en-AE", "uae"), ("en-GB", "uk"), ("en-AU", "australia")))
    doc = f'''<!DOCTYPE html>
<html lang="en" data-assets="{A}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{robots}
<title>{e(title)}</title>
<meta name="description" content="{q(desc)}">
{og}<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#ffffff">
<link rel="icon" href="{A}brand/teckli-favicon.svg" type="image/svg+xml">
<link rel="icon" href="{A}brand/teckli-favicon-32.png" type="image/png" sizes="32x32">
<link rel="apple-touch-icon" href="{A}brand/teckli-apple-touch-180.png">
<link rel="manifest" href="/site.webmanifest">
<link rel="preload" href="{A}fonts/geist-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{A}teckli.css?v={VER['css']}">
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
<script src="/site.config.js"></script>
<script src="/marketing.js"></script>
<script src="{A}teckli.js?v={VER['js']}"></script>
</body>
</html>
'''
    doc = doc.replace("{{A}}", A).replace("{{R}}", A)
    assert "{{" not in doc, re.search(r"\{\{\w+", doc)[0]
    doc = re.sub(r'<button([^>]*?) data-live="(sign-up|sign-in)">(.*?)</button>', app_link, doc, flags=re.S)
    doc = re.sub(r'(href|data-l)="([a-z-]+)\.html(#[\w-]*)?"', lambda m: f'{m[1]}="/{C.SEO[m[2]][0]}{m[3] or ""}"', doc)
    assert ".html" not in re.sub(r"<script.*?</script>", "", doc, flags=re.S) and "data-live" not in doc, name
    to = os.path.join(OUT, path)
    os.makedirs(to, exist_ok=True)
    open(os.path.join(to, "index.html"), "w", encoding="utf-8").write(doc)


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
    li = "".join(f'<li><a href="{s}.html">{img(C.TRADES[s]["pic"], C.TRADES[s]["alt"], POS.get(s, ""))}<h3>{e(n)}</h3><p class="asks">{"<b>Starts from</b> a general template" if s == "general-repair" else "<b>Asks for</b> " + e(a[0] + a[1:] if a[:2].isupper() else a[0].lower() + a[1:])}</p></a></li>' for n, s, _, a in C.NAV if s != ("general-repair" if skip in ("tailor", "watch-repair") else skip))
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
        ("Phones", "phone-repair", "iphone-mat-600"), ("Washers and dryers", "appliance-repair", "washer-600"), ("Cars and trucks", "auto-repair", "mechanic-stool-600"), ("Boats", "marine-repair", "boat-engine-600"), ("Suits and dresses", "tailor", "tailor-fitting-1280"),
        ("Generators and mowers", "small-engine-repair", "generator-yard-600"), ("Watches", "watch-repair", "watch-bench-1280"), ("Motorcycles", "auto-repair", "motorcycle-600"), ("Power tools", "small-engine-repair", "tools-wall-600"), ("Jewelry", "watch-repair", "gem-setting-1280"), ("Bowling balls", "general-repair", "bowling-balls-1280")])
    return f'''<section class="strip" aria-labelledby="stripTitle"><h2 class="strip-h" id="stripTitle">One place for every kind of repair</h2><div class="strip-v"><ul class="strip-t">{items}</ul></div></section>
'''


def words(k):
    """Every line of the sample job, ready to print."""
    t, n = C.SAMPLE[k], "\u00a0"
    item = t["item"] if k in ("phone", "car") else t["item"][0].lower() + t["item"][1:]
    tot = sum(v for _, v in t["lines"])
    d = {"item": t["item"].replace(" ", n), "shop": t["shop"], "in": f'Chris {t["brought"]} {t["a"]}', "yes": f"Approved, ${tot}. Work started", "paid": f"Payment recorded, ${tot}.00", "hi": f'Hi Chris, we have your {item}. Follow it here any time.', "busy": f'{t["who"]} is working on your {t["what"]}.',
         "fitted": t["fitted"], "ready": f'Your {item} is ready. We\'re open until 6:00 pm.', "due": f"Main Street Co., ${tot}.00 to pay", "paidp": f"Paid ${tot}.00", "sum": f"${tot}", "total": f"${tot}.00", "who": f'Chris, {item.replace(" ", n)}', "wo": C.WO[k], "tag": f'Sample {t["shop"]}'}
    for i, (a, v) in enumerate(t["lines"]):
        d[f"l{i}"], d[f"v{i}"] = a, f"${v}"
    for i, (a, v) in enumerate(t["parts"]):
        d[f"p{i}"], d[f"ps{i}"] = a, v
    for i, a in enumerate(t["tasks"]):
        d[f"t{i}"] = a
    return d


def jimg(k, i, alt=True):
    n, a = C.SAMPLE[k]["shots"][i]
    return img(n, a if alt else "").replace("<img ", f'<img data-jp="{i}" ', 1)


def figures(k):
    """A sample month for the trade. Parts, labor and commission come off sales, and every column adds up."""
    t = C.SAMPLE[k]
    sales = 61500 * t["size"]
    rows = []
    for n, share, p, lab in t["types"]:
        v = round(sales * .81 * share)
        a, b, c = round(v * p), round(v * lab), round(v * .05)
        rows.append((n, v, a, b, c, v - a - b - c))
    rows.sort(key=lambda r: -r[5])
    jobs = [sum(r[i] for r in rows) for i in range(1, 6)]
    cs = round(sales * .19)
    cp = round(cs * .57)
    tech = []
    for i, (n, a, b) in enumerate((("Alex", .39, .41), ("Jordan", .34, .32), ("Sam", 0, 0))):
        tech.append((n, round(jobs[0] * a), round(jobs[4] * b)) if i < 2 else (n, jobs[0] - sum(x[1] for x in tech), jobs[4] - sum(x[2] for x in tech)))
    return rows, jobs, cs, cp, tech


def report(k):
    rows, jobs, cs, cp, tech = figures(k)
    t, m = C.SAMPLE[k], lambda v: f"${v:,}"
    sales, profit = jobs[0] + cs, jobs[4] + cp
    best = max(rows, key=lambda r: r[5] / r[1])
    split = [("Profit", profit, "#0b49e0"), ("Labor", jobs[2], "#6d9bf8"), ("Parts", jobs[1], "#a9c5ff"), ("Counter stock", cs - cp, "#cbd3e1"), ("Commission", jobs[3], "#8a95aa")]
    split[1:] = sorted(split[1:], key=lambda x: -x[1])
    assert sum(x[1] for x in split) == sales
    bar = "".join(f'<i style="flex:{v / sales:.4f} 0 0;background:{c}"></i>' for _, v, c in split)
    key = "".join(f'<li><i style="background:{c}"></i>{n}<b>{m(v)}</b></li>' for n, v, c in split)
    people = "".join(f'<tr><th scope="row"><i class="av {c}" aria-hidden="true">{n[0]}</i>{n}</th><td>{m(a)}</td><td>{m(b)}</td></tr>' for (n, a, b), c in zip(tech, "ajm"))
    one = f'''<div class="rx-big"><p>Profit in December</p><b class="rx-n">{m(profit)}</b><em><i class="rx-up">Up {t["up"]}% on November</i>Before rent and other running costs</em></div>
      <div class="rx-c"><h3>Where {m(sales)} of sales went</h3><div class="rx-split" aria-hidden="true">{bar}</div><ul class="rx-key">{key}</ul></div>
      <div class="rx-c"><h3>Jobs</h3><b class="rx-m">{m(jobs[4])}</b><p>Profit on {m(jobs[0])} of sales</p></div>
      <div class="rx-c"><h3>Counter sales</h3><b class="rx-m">{m(cp)}</b><p>Profit on {m(cs)} of sales</p></div>
      <div class="rx-c rx-t"><table><thead><tr><th scope="col">Technician</th><th scope="col">Job sales</th><th scope="col">Profit</th></tr></thead><tbody>{people}</tbody></table></div>'''
    top = rows[0][5]
    bars = "".join(f'<li><span>{e(r[0])}</span><i><u style="width:{r[5] / top * 100:.1f}%"></u></i><b>{m(r[5])}</b></li>' for r in rows)
    tr = "".join(f'<tr><th scope="row">{e(r[0])}</th>' + "".join(f"<td>{m(v)}</td>" for v in r[1:]) + f"<td>{round(r[5] / r[1] * 100)}%</td></tr>" for r in rows)
    two = f'''<div class="rx-big"><p>Most profitable work in December</p><b class="rx-h">Top earner: {e(rows[0][0][0].lower() + rows[0][0][1:])}.</b><em>Best margin: {e(best[0][0].lower() + best[0][1:])}. You keep {round(best[5] / best[1] * 100)} cents of each dollar.</em></div>
      <div class="rx-c rx-b"><h3>Profit by type of work</h3><ol>{bars}</ol></div>
      <div class="rx-c rx-t wide"><table><thead><tr><th scope="col">Type of work</th><th scope="col">Sales</th><th scope="col">Parts</th><th scope="col">Labor</th><th scope="col">Commission</th><th scope="col">Profit</th><th scope="col">Kept</th></tr></thead><tbody>{tr}</tbody></table></div>'''
    return one, two


def reports(k):
    one, two = report(k)
    return f'''<section class="sec rep" id="reports" aria-labelledby="repTitle">
  <div class="wrap">
    <div class="head row">
      <h2 class="title" id="repTitle">See which work pays.</h2>
      <div><p class="lede">What you made after parts, labor and commissions, by technician and type of work.</p>
      <div class="bill" role="group" aria-label="Report shown" id="repPick"><button type="button" aria-pressed="true">Total profit</button><button type="button" aria-pressed="false">By type of work</button></div></div>
    </div>
    <div class="win rxw"><div class="win-top"><b>Reports</b><span class="tag" data-j="tag">Sample {e(C.SAMPLE[k]["shop"])}</span></div>
    <div class="reps"><div class="rep-s rx">{one}</div><div class="rep-s rx two" hidden>{two}</div></div></div>
    <p class="cap">Sample data. Reports are on Shop and Pro.</p>
  </div>
</section>
'''


def samples():
    """The other trades' jobs and reports, read by teckli.js when a visitor picks one."""
    d = {k: {"w": words(k), "pics": [[src(n), a] for n, a in t["shots"]], "size": t["size"], "many": t["many"]} for k, t in C.SAMPLE.items()}
    out = f'<script type="application/json" id="jobs">{json.dumps(d, ensure_ascii=False).replace("</", "<" + chr(92) + "/")}</script>\n'
    for k in C.SAMPLE:
        one, two = report(k)
        out += f'<template data-rep="{k}"><div>{one}</div><div>{two}</div></template>\n'
    return out


def both():
    w = words("phone")
    J = lambda k: f'<span data-j="{k}">{e(w[k])}</span>'
    steps = [("Checked in", "A text with a tracking link"), ("Approves the estimate", "Each line, then a signature"), ("Watches it move", "No need to call and ask"), ("Ready", "The moment it's done"), ("Paid", "At the counter, receipt by text")]
    bs = "".join(f'<button type="button" aria-pressed="{"true" if i == 0 else "false"}"><b>{e(a)}</b><em>{e(b)}</em></button>' for i, (a, b) in enumerate(steps))
    log = [("in", "Alex, 9:12 am"), ("Estimate sent by text", "Jordan, 12:02 pm"), ("yes", "Signed by Chris, 12:05 pm"), ("Ready for pickup. Chris told", "Alex, Tue 3:40 pm"), ("paid", "Sam, Tue 5:12 pm")]
    lg = "".join(f'<li class="ok"><b>{J(a) if a in w else e(a)}</b><span>{e(b)}</span></li>' for a, b in log)
    line = lambda n: f'<li class="on"><i>{CHECK}</i>{J(f"l{n}")}<b>{J(f"v{n}")}</b></li>'
    bar = lambda n: '<p class="cs-m">' + "".join(f'<i{" class=on" if i < n else ""}></i>' for i in range(4)) + "</p>"
    scr = [
        f'<p class="cs-day">Today 9:12 am</p><p class="bub out">{J("hi")}</p><p class="cs-link"><b>Your repair at Main Street Co.</b><em>Work order {J("wo")}</em></p><p class="bub in">Great, thanks!</p>',
        f'<p class="ph-shop">Main Street Co.</p><p class="ph-t">Your estimate</p><ul class="cs-l">{line(0)}{line(1)}{line(2)}</ul><p class="cs-sum">Total<b>{J("sum")}</b></p><p class="cs-b">Approved and signed</p>',
        f'<p class="ph-shop">Main Street Co.</p><p class="ph-t">{J("busy")}</p>{bar(3)}<div class="cs-pic">{jimg("phone", 0)}</div><p class="cs-n"><b>{J("fitted")}</b><em>Photo added 2:14 pm</em></p>',
        f'<p class="cs-day">Tuesday 3:40 pm</p><p class="bub out">{J("ready")}</p><p class="bub in">On my way.</p><p class="cs-link"><b>Ready for pickup</b><em>{J("due")}</em></p>',
        f'<div class="cs-ok">{CHECK}</div><p class="ph-t c">{J("paidp")}</p><p class="cs-c">Thanks, Chris. Your receipt and repair history stay on your link.</p><ul class="cs-l r"><li>Card<b>{J("total")}</b></li><li>Work order<b>{J("wo")}</b></li></ul>']
    cs = "".join(f'<div class="cs{" msg" if i in (0, 3) else ""}"{"" if i == 0 else " hidden"}>{s}</div>' for i, s in enumerate(scr))
    return f'''<section class="sec" id="both" aria-labelledby="bothTitle">
  <div class="wrap">
    <div class="head"><h2 class="title" id="bothTitle">One job, seen from both sides of the counter.</h2><p class="lede">Your customer follows along on their phone. Your team sees every answer on the work order.</p></div>
    <div class="both">
      <div class="bs" role="group" aria-label="Steps of the job">{bs}</div>
      <div class="bothp"><div class="ph"><div class="ph-s">{cs}</div></div></div>
      <div class="win bothl"><div class="win-top"><b>{J("wo")}</b><i class="st" id="bothSt" data-s="new">New</i></div><ol class="blog">{lg}</ol><p class="cap">Sample data, <span data-j="shop">{e(w["shop"])}</span></p></div>
    </div>
  </div>
</section>
'''


def pieces():
    w = words("phone")
    t = re.sub(r"\[\[(\w+)\]\]", lambda m: f'<span data-j="{m[1]}">{e(w[m[1]])}</span>', sec("pieces"))
    return re.sub(r"\[\[pic (\d)\]\]", lambda m: jimg("phone", int(m[1])), t)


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
    note = "It keeps the item, its brand, model and serial number, and its history." if slug in ("appliance-repair", "watch-repair") else "Nothing is missing when the job reaches the bench."
    page(slug, phead(e(t["h1"]), t["lede"], right, '<a href="industries.html">Industries</a>', cls="t") + f'''<section class="sec grey" aria-labelledby="inTitle">
  <div class="wrap two-col">
    <div class="copy"><h2 class="title" id="inTitle">{ttl}</h2><p class="lede">Check-in starts from {e(tpl)}. {note}</p><ul class="who ticks">{who}</ul></div>
    <div class="win intakew"><div class="win-top"><b>New job</b><span class="tag">Sample data</span></div><dl class="kv intake">{fields}</dl><p class="intake-f"><span class="ubtn">Create job</span></p></div>
  </div>
</section>
<section class="sec" aria-labelledby="fiveTitle">
  <div class="wrap"><div class="head"><h2 class="title" id="fiveTitle">From check-in to paid.</h2></div><ol class="five">{five}</ol></div>
</section>
{pos_trade(slug)}<section class="sec" aria-labelledby="fTitle">
  <div class="wrap two-col top"><div><h2 class="title stick" id="fTitle">What you get at the bench.</h2></div><ul class="feats">{feats}</ul></div>
</section>
''' + (own_page() if slug == "general-repair" else "") + reports(C.TRADE_JOB[slug]) + free_links(slug) + faq(t["faq"] + [C.COST, C.MOVE], f'{"Good questions" if slug == "general-repair" else t["name"] + ", answered"}.') + trades(skip=slug) + end(item=nb[0].lower() + nb[1:] if nb[0].isupper() else nb))


def own_page():
    li = "".join(f'<li><a href="{s}.html"><b>{n}</b>{ARR}</a></li>' for n, s in (("Tailoring and alterations", "tailor"), ("Watches and jewelry", "watch-repair"), ("Appliances", "appliance-repair")))
    return f'''<section class="sec grey" aria-labelledby="ownTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="ownTitle">These have a page of their own.</h2></div><ul class="links">{li}</ul></div></section>
'''


def free_links(slug=""):
    li = "".join(f'<li><a href="{s}.html"><b>{n}</b>{ARR}</a></li>' for n, s in (("Repair ticket to fill in and print", "repair-ticket"), ("Repair price calculator", "repair-price")) if s != slug)
    return f'''<section class="sec grey" aria-labelledby="freeTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="freeTitle">{"Another one, also free." if slug.startswith("repair-") else "Still on paper? Take these."}</h2><p class="lede">Free to use, with no sign-up.</p></div><ul class="links">{li}</ul></div></section>
'''


def place(k):
    t = C.PLACES[k]
    kv = "".join(f"<div><dt>{e(a)}</dt><dd>{e(v)}</dd></div>" for a, v in t["setup"])
    feats = "".join(f"<li><h3>{e(a)}</h3><p>{e(v)}</p></li>" for a, v in t["feats"])
    right = f'''<div class="phead-pic">{img(t["pic"], t["alt"], lazy=False)}<div class="th-job"><div><b>{e(t["job"][0])}</b><em>{e(t["job"][1])}</em></div><i class="st" data-s="ready">Ready</i></div><span class="tag">Sample job</span></div>'''
    page(k, phead(e(t["h1"]), t["lede"], right, cls="t") + f'''<section class="sec grey" aria-labelledby="plTitle"><div class="wrap two-col">
  <div class="copy"><h2 class="title" id="plTitle">Set for your country from the first job.</h2><p class="lede">{e(t.get("sign", "Pick the country when you sign up. The currency and the tax are filled in, and you can change either one."))}</p></div>
  <div class="win"><div class="win-top"><b>New shop</b><span class="tag">Sample data</span></div><dl class="kv intake kv-p">{kv}</dl></div>
</div></section>
<section class="sec" aria-labelledby="plfTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="plfTitle">What your shop gets.</h2></div><ul class="feats">{feats}</ul></div></section>
''' + calc() + trades(lead=False) + free_links(k) + faq(t["faq"] + [C.MOVE], "Before you ask.") + end())


# ── free tools ─────────────────────────────────────────────────────────

CUR = '<select id="{}"><option value="$">US dollar, $</option><option value="₹">Indian rupee, ₹</option><option value="AED ">UAE dirham, AED</option><option value="£">British pound, £</option><option value="€">Euro, €</option></select>'


def ticket():
    opts = "".join(f'<option value="{q(i)}">{e(n)}</option>' for n, i in C.TICKET)
    f = lambda k, lab, extra="": f'<label>{lab}<input data-tk="{k}" autocomplete="off"{extra}></label>'
    row = lambda k, lab, c="": f'<div class="tk-r{c}"><dt{" id=tkIdLab" if k == "id" else ""}>{lab}</dt><dd data-tko="{k}"></dd></div>'
    page("repair-ticket", phead("Free repair ticket template", "Fill it in here, then print it or save it as a PDF. You can also print it blank and write on it. Nothing you type leaves your browser.", ctas=False, cls="wide") + f'''<section class="sec tight" id="ticket" aria-label="Repair ticket"><div class="wrap tk">
  <form class="tk-f" id="tkForm" autocomplete="off">
    <label>What do you repair?<select id="tkTrade">{opts}</select></label>
    {f("shop", "Shop name")}{f("phone", "Shop phone", ' type="tel"')}
    <div class="tk-2">{f("no", "Ticket number")}{f("due", "Ready by", ' type="date"')}</div>
    {f("who", "Customer")}{f("tel", "Customer phone", ' type="tel"')}{f("item", "Item, brand and model")}
    <label><span id="tkIdIn">{e(C.TICKET[0][1])}</span><input data-tk="id" autocomplete="off"></label>
    <label>What's wrong<textarea data-tk="bad" rows="2"></textarea></label>
    <label>Condition and what came with it<textarea data-tk="cond" rows="2"></textarea></label>
    <div class="tk-2">{f("est", "Estimate")}{f("dep", "Deposit paid")}</div>
    <div class="ctas"><button class="btn btn-solid" type="button" id="tkPrint">Print or save as PDF</button><button class="btn btn-line" type="reset">Clear it</button></div>
  </form>
  <div class="win tk-s" id="tkSheet"><div class="tk-h"><div><b data-tko="shop"></b><span data-tko="phone"></span></div><p>Repair ticket<em>No. <span data-tko="no"></span></em></p></div>
    <dl>{row("who", "Customer")}{row("tel", "Phone")}{row("item", "Item")}{row("id", e(C.TICKET[0][1]))}{row("bad", "What's wrong", " full tall")}{row("cond", "Condition and what came with it", " full tall")}{row("est", "Estimate")}{row("dep", "Deposit paid")}{row("due", "Ready by")}<div class="tk-r"><dt>Date in</dt><dd></dd></div></dl>
    <p class="tk-t">I agree to the work described above. Please call me before doing any work that costs more than the estimate.</p>
    <div class="tk-g"><span>Customer signature</span><span>Date</span></div></div>
</div></section>
<section class="sec grey" aria-labelledby="tkTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="tkTitle">What a repair ticket should record.</h2></div><ol class="feats one steps">{"".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in C.TICKET_TIPS)}</ol></div></section>
<section class="sec" aria-labelledby="tkIds"><div class="wrap"><div class="head"><h2 class="title" id="tkIds">The number to write down, by trade.</h2></div><div class="wt"><table><thead><tr><th scope="col">What you repair</th><th scope="col">Number</th><th scope="col">Where to find it</th></tr></thead><tbody>{"".join(f'<tr><th scope="row">{e(a)}</th><td>{e(b)}</td><td>{e(d)}</td></tr>' for a, b, d in C.TICKET_IDS)}</tbody></table></div></div></section>
''' + free_links("repair-ticket") + faq(C.TICKET_FAQ, "About this ticket.", more=False) + end("When paper stops keeping up."))


def pricer():
    f = lambda k, lab, v, mx, unit="": f'<label>{lab}<span class="pr-i"><input id="pr{k}" type="number" inputmode="decimal" min="0" max="{mx}" step="any" value="{v}">{f"<i>{unit}</i>" if unit else ""}</span></label>'
    out = lambda k, lab, v, c="": f'<div class="pr-o{c}"><dt>{lab}</dt><dd id="pr{k}">{v}</dd></div>'
    page("repair-price", phead("Repair price calculator", "Work out what to charge your customer for a repair, and what you keep. Put in your own numbers. Nothing you type leaves your browser.", ctas=False, cls="wide") + f'''<section class="sec tight" id="pricer" aria-label="Repair price calculator"><div class="wrap"><div class="calc pr">
  <form class="tk-f" autocomplete="off"><label>Currency{CUR.format("prCur")}</label>
    <div class="tk-2">{f("Part", "Part cost", 80, 1000000)}{f("Mark", "Part markup", 40, 1000, "%")}</div>
    <div class="tk-2">{f("Min", "Time on the job", 45, 10000, "min")}{f("Rate", "Your labor rate, per hour", 90, 100000)}</div>
    {f("Cost", "What an hour costs you, wages and overhead", 50, 100000)}</form>
  <div aria-live="polite"><dl>{out("Price", "Charge the customer", "$179.50", " top")}{out("P", "Part, with markup", "$112.00")}{out("L", "Labor", "$67.50")}{out("C", "Your cost, part and time", "$117.50")}{out("K", "You keep", "$62.00")}{out("M", "Margin", "35%")}</dl><p class="cap">Before tax. The numbers filled in are an example, so replace them with yours.</p></div>
</div></div></section>
<section class="sec" aria-labelledby="hrTitle"><div class="wrap"><div class="calc pr" id="hourly">
  <form class="tk-f" autocomplete="off"><h2 class="title" id="hrTitle">What does your hour cost?</h2><p class="lede">Add up a month, then divide by the hours you can bill.</p>
    <div class="tk-2">{f("Rent", "Rent and bills, a month", 3000, 10000000)}{f("Wage", "Wages, a month", 6000, 10000000)}</div>
    <div class="tk-2">{f("Hours", "Hours worked, all techs", 320, 100000)}{f("Bill", "Share you can bill", 60, 100, "%")}</div></form>
  <div aria-live="polite"><dl>{out("H", "An hour costs you", "$46.88", " top")}{out("B", "Hours you can bill", "192")}{out("T", "To keep 30%, charge", "$66.96")}</dl><p class="cap">An example until you put in your own month.</p></div>
</div></div></section>
<section class="sec" aria-labelledby="prTitle"><div class="wrap two-col top"><div><h2 class="title stick" id="prTitle">How to price a repair.</h2></div><ol class="feats one steps">{"".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in C.PRICE_TIPS)}</ol></div></section>
''' + free_links("repair-price") + faq(C.PRICE_FAQ, "Pricing questions.", more=False) + end("See what every job earns."))


# ── pages ──────────────────────────────────────────────────────────────

def table():
    cell = lambda v: f'<td>{CHECK}<span class="vh">Included</span></td>' if v == 1 else '<td class="no"><span class="vh">Not included</span></td>' if v in (0, "") else f"<td>{e(v)}</td>"
    rows = "".join(f'<tr><th scope="row">{e(r[0])}</th>{"".join(cell(v) for v in r[1:])}</tr>' for r in C.TABLE)
    return f'''<section class="sec tight" id="compare" aria-labelledby="cmpTitle"><div class="wrap"><div class="head"><h2 class="title" id="cmpTitle">What's in each plan.</h2></div>
<div class="wt"><table><thead><tr><th scope="col"><span class="vh">Feature</span></th><th scope="col">Solo<em>$29</em></th><th scope="col">Shop<em>$69</em></th><th scope="col">Pro<em>$129</em></th></tr></thead><tbody>{rows}</tbody></table></div></div></section>
'''


def calc():
    step = lambda k, lab, n, one: f'<div class="cstep"><p>{lab}</p><div><button type="button" data-step="{k}-1" aria-label="Fewer">{svg("minus")}</button><output><b id="c{k.upper()}">{n}</b> <span id="c{k.upper()}n">{one}</span></output><button type="button" data-step="{k}+1" aria-label="More">{svg("plus")}</button></div></div>'
    return f'''<section class="sec tight" aria-labelledby="calcTitle"><div class="wrap"><div class="calc" id="calc">
  <div><h2 class="title" id="calcTitle">What will Teckli cost you?</h2><p class="lede">Set your team and your locations. That's all we need.</p>{step("p", "People", 4, "people")}{step("l", "Locations", 1, "location")}
    <div class="bill cbill" role="group" aria-label="Pay monthly or yearly"><button type="button" aria-pressed="true" data-cy="0">Monthly</button><button type="button" aria-pressed="false" data-cy="1">Yearly, 2 months free</button></div></div>
  <div class="cans"><div aria-live="polite"><p class="cfit">Your plan: <b id="cFit">Shop</b></p><p class="cbig"><b id="cSum">$69</b> <span id="cPer">a month</span></p>
    <ul class="clines" id="cLines"><li><span>Shop, with 4 people and 1 location</span><b>$69</b></li></ul></div>
    <button class="btn btn-solid" type="button" data-live="sign-up">Start free trial</button>
    <p class="cap" id="cUp">Need payroll, purchase orders or stock transfers? Pro is $129 a month.</p><p class="cap">Prices in US dollars. No setup fee.</p></div>
</div></div></section>
'''


ICON = {
 "screen": '<rect x="6.500" y="2.500" width="11" height="17" rx="2"/><path d="M9.500 11l5-5M9.500 15l5-5M10 19.500v2h5"/>',
 "battery": '<rect x="2.500" y="7" width="16.500" height="10" rx="2.500"/><path d="M21.500 10.500v3M6.500 10.500v3M10.500 10.500v3M14.500 10.500v3"/>',
 "wrench": '<path d="M14.800 6.200a4.500 4.500 0 0 1 5.600-2.600l-3 3 .8 2.200 2.200.8 1.100-1.100a4.500 4.500 0 0 1-6.300 4.700L8 20.400a2.100 2.100 0 0 1-3-3l7.300-7.200a4.500 4.500 0 0 1 2.500-4z" transform="translate(-1 0)"/>',
 "glass": '<rect x="3.500" y="6.500" width="11" height="15" rx="2"/><path d="M8.500 2.500h10a2 2 0 0 1 2 2v12M6.500 14.500l4.500-4.500M7.500 17.500l4-4"/>',
 "disc": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.500"/>',
 "filter": '<path d="M5 6.500h14v11a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM7.500 6.500v-3h9v3M9 10.500v6M12 10.500v6M15 10.500v6"/>',
 "drop": '<path d="M12 3s6.500 7 6.500 11.500a6.500 6.500 0 0 1-13 0C5.500 10 12 3 12 3zM9 14.500a3 3 0 0 0 3 3"/>',
 "blade": '<path d="M3 17L19.500 4.500l1.500 2L6 19.500zM12.500 10.500l2 2.600"/>',
 "bulb": '<path d="M9 16.500c0-2-3-3.500-3-7a6 6 0 0 1 12 0c0 3.500-3 5-3 7zM9.500 19.500h5M10.500 22h3"/>',
 "gauge": '<path d="M4 18a9 9 0 1 1 16 0zM12 14.500l4-5"/>',
 "gear": '<circle cx="12" cy="12" r="6.500"/><circle cx="12" cy="12" r="2.500"/><path d="M12 2.500v3M12 18.500v3M2.500 12h3M18.500 12h3M5.300 5.300l2.100 2.100M16.600 16.600l2.100 2.100M5.300 18.700l2.100-2.100M16.600 7.400l2.100-2.100"/>',
 "belt": '<rect x="2.500" y="6.500" width="19" height="11" rx="5.500"/><circle cx="8" cy="12" r="2"/><circle cx="16" cy="12" r="2"/>',
 "cable": '<path d="M7 9v6.500a3.500 3.500 0 0 0 7 0v-7a3 3 0 0 1 6 0V15M5 3.500h4V9H5zM18 15h4v5.500h-4z" transform="translate(-1.500 0)"/>',
 "plug": '<path d="M10 2.500h4v4h-4zM8.500 6.500h7v5h-7zM10 11.500h4v6h-4zM12 17.500v2.500h3"/>',
 "box": '<path d="M3.500 8L12 3.500 20.500 8v8.500L12 21l-8.500-4.500zM3.500 8l8.500 4.500L20.500 8M12 12.500V21"/>',
 "zip": '<path d="M8 2.500v19M16 2.500v19M8 5h3M8 9h3M13 7h3M13 11h3M10.500 13h3v6h-3z"/>',
 "buttons": '<circle cx="8.500" cy="8.500" r="5.500"/><circle cx="16.500" cy="16.500" r="4.500"/><path d="M7 7.500v.1M10 7.500v.1M7 10v.1M10 10v.1M15.500 16.500v.1M17.500 16.500v.1"/>',
 "hanger": '<path d="M9.500 6a2.500 2.500 0 1 1 3.500 2.300c-.7.300-1 .7-1 1.500l8.500 6c1 .8.700 2.200-.7 2.200H4.200c-1.400 0-1.700-1.400-.7-2.200l8.500-6"/>',
 "scissors": '<circle cx="6" cy="6.500" r="2.800"/><circle cx="6" cy="17.500" r="2.800"/><path d="M8.300 8.200L20.500 17M8.300 15.800L20.500 7"/>',
 "tie": '<path d="M9.500 2.500h5l-1 4.500 3 11-4.500 3.500L7.500 18l3-11zM10.500 7h3"/>',
 "ring": '<circle cx="12" cy="15" r="6.500"/><path d="M9 8.800L7.500 5.500 9.500 3h5l2 2.500L15 8.800M7.500 5.500h9"/>',
 "pen": '<path d="M6.500 14.500L16 3.500l4 3.500-9.500 11-4.500 1zM13.500 6.500l4 3.500M3 21.500c2-1.500 3.500 1.500 5.500 0s3.500 1.500 5.500 0"/>',
 "spray": '<path d="M8 10.500h7l1.500 4v7h-10v-7zM9.500 10.500V6h4v4.500M7 3.500h7.500V6H7zM18 3v.1M20.500 2v.1M20.500 5v.1M6.500 15.500h10"/>',
 "oil": '<path d="M6 7.500h9l3.500 3.500v10.500H6zM8.500 7.500v-4h4v4M12 11.500s2.500 2.600 2.500 4.200a2.500 2.500 0 0 1-5 0c0-1.600 2.500-4.200 2.500-4.200z"/>',
 "strap": '<circle cx="12" cy="12" r="4.500"/><path d="M9 8.500l.8-6h4.400l.8 6M9 15.500l.8 6h4.400l.8-6"/>',
}


def pos_pic(k, small=""):
    return img(k).replace('width="600" height="400"', "").replace('width="1280" height="853"', 'width="418" height="210"') if k.startswith("pos-") else f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICON[k]}</svg>'


def pos_data(ks=tuple(C.TILL_SHOP)):
    d = {"sets": {k: [dict(n=n, p=p, s=s, i=pos_pic(i), t=t) for n, p, s, i, t in C.TILL[k]] for k in ks}, "shops": {k: shop_of(k) for k in ks}, "names": {k: C.TILL_NAME[k] for k in ks}}
    return f'<script type="application/json" id="tills">{json.dumps(d, ensure_ascii=False).replace("</", "<" + chr(92) + "/")}</script>\n'


def shop_of(k):
    return C.SAMPLE[k]["shop"] if k in C.SAMPLE else "repair shop"


def sale_lines(k="phone", on=(0, 3, 5), live=True):
    t = C.TILL[k]
    step = lambda i, n: (f'<button type="button" data-q="{i},-1" aria-label="One less, {q(n)}">{svg("minus")}</button><b>1</b><button type="button" data-q="{i},1" aria-label="One more, {q(n)}">{svg("plus")}</button>' if live else f'<i>{svg("minus")}</i><b>1</b><i>{svg("plus")}</i>')
    return "".join(f'<li><i class="po-i t{t[i][4]}">{pos_pic(t[i][3])}</i><div><p>{e(t[i][0])}</p><span class="po-q">{step(i, t[i][0])}</span></div><b>${t[i][1]}</b></li>' for i in on)


def pos(k="phone"):
    t, on = C.TILL[k], (0, 3, 5)
    tot = sum(t[i][1] for i in on)
    b = tot // 50 * 50 + 50
    menu = "".join(f"<p>{h}</p>" + "".join(f"<span{' class=on' if x == 'Sales' else ''}>{x}</span>" for x in xs) for h, xs in (("Front desk", ("Inquiries", "Appointments", "Chats")), ("Workshop", ("Work orders", "Tasks")), ("Commerce", ("Sales", "Invoices", "Inventory"))))
    side = f'<div class="po-side" aria-hidden="true"><b>Main Street <span id="poName">{C.TILL_NAME[k]}</span></b>{menu}</div>'
    phone = f'<div class="ph po-mini" aria-hidden="true"><div class="ph-s"><div id="poMini"><div class="po-h"><b>Sale</b><span class="pm-n">3 items</span></div><div class="po-c"><i class="av c">C</i><p><b>Chris</b><span>(555) 010-0142</span></p></div><ul class="po-ls">{sale_lines(k, live=False)}</ul><div class="po-f"><p class="po-tot"><span>Total</span><b class="pm-t">${tot}</b></p><div class="po-w"><span class="on">Cash</span><span>Card</span><span>Bank</span></div><p class="ubtn po-go">Charge ${tot}</p></div></div><div class="pm-ok" hidden><div class="po-ok">{CHECK}</div><p class="po-pd"></p><p class="po-sub">Receipt ready</p></div></div></div>'
    tiles = "".join(f'<li><button type="button" class="po-t{" on" if i in on else ""}" data-i="{i}"><i class="po-i t{x[4]}">{pos_pic(x[3])}</i><span><b>{e(x[0])}</b><strong>${x[1]}</strong><em>{x[2]}</em></span><u>{1 if i in on else ""}</u></button></li>' for i, x in enumerate(t))
    ways = "".join(f'<button type="button" data-pay="{w}" aria-pressed="{"true" if w == "Cash" else "false"}">{w}</button>' for w in ("Cash", "Card", "Bank"))
    cash = "".join(f'<button type="button" data-cash="{v}" aria-pressed="{"true" if v == tot else "false"}">${v}</button>' for v in (tot, b, b + (50 if b % 100 else 100)))
    return f'''<div class="pos-w"><div class="win pos" id="pos" data-k="{k}">
      <div class="win-top"><b>Sales</b><span class="tag" id="poTag">Sample {e(shop_of(k))}</span></div>
      <div class="po">{side}
        <div class="po-l"><label class="po-s"><span class="vh">Search items</span><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.500" cy="10.500" r="6.500"/><path d="M15.500 15.500L21 21"/></svg><input type="search" id="poFind" placeholder="Search items" autocomplete="off"></label>
          <ul class="po-g" id="poGrid">{tiles}</ul><p class="po-n" id="poNone" hidden>Nothing by that name in this sample.</p></div>
        <div class="po-r" role="group" aria-label="Current sale">
          <div class="po-h"><b>Sale</b><span id="poCount">3 items</span><button type="button" id="poClear">Clear</button></div>
          <div class="po-c"><i class="av c" aria-hidden="true">C</i><p><b>Chris</b><span>(555) 010-0142</span></p></div>
          <div class="po-z"><div class="po-a" id="poOpen"><ul class="po-ls" id="poLines">{sale_lines(k)}</ul>
            <div class="po-f"><p class="po-tot"><span>Total</span><b id="poSum">${tot}</b></p>
              <div class="po-w" role="group" aria-label="Paid by">{ways}</div>
              <div class="po-k" id="poCash" role="group" aria-label="Cash received">{cash}</div><p class="po-m" id="poMachine" hidden></p>
              <p class="po-ch"><span>Change to give</span><b id="poChange">$0</b></p>
              <button type="button" class="ubtn po-go" id="poGo">Charge ${tot}</button></div></div>
          <div class="po-d" id="poDone" hidden><div class="po-ok">{CHECK}</div><p class="po-pd" id="poPaid"></p><p class="po-sub" id="poHow"></p><div class="po-slip" aria-hidden="true"><div id="poSlip"></div></div>
            <div class="po-x" role="group" aria-label="Receipt"><button type="button" data-rc="Receipt printed.">Print</button><button type="button" data-rc="Receipt emailed to Chris.">Email</button><button type="button" data-rc="Receipt sent to Chris on WhatsApp.">WhatsApp</button></div><p class="po-sent" id="poSent" role="status"></p>
            <button type="button" class="ubtn po-go" id="poNext">Next sale</button></div></div>
        </div>
      </div>
    </div>{phone}</div>'''


def pains(items):
    return '<ul class="pains">' + "".join(f'<li><h3>{e(x[0])}</h3><p>{e(x[1])}</p>{f"<p class=plan-n>On {x[2]}</p>" if len(x) > 2 else ""}</li>' for x in items) + "</ul>"


def pos_home():
    return f'''<section class="sec grey" id="counter" aria-labelledby="posTitle">
  <div class="wrap">
    <div class="head row"><h2 class="title" id="posTitle">A repair shop POS, already built in.</h2><div><p class="lede">Sell a part, the labor to fit it and something off the shelf, all in one sale. No second till to add up at closing time.</p><a class="link" href="repair-shop-pos.html">See the POS {ARR}</a></div></div>
    {pos()}
    <p class="cap">Sample data. Go on, ring something up. The POS is on every plan, and stock levels are on Shop and Pro.</p>
    {pains(C.POS_PAIN)}
  </div>
</section>
''' + pos_data()


def pos_trade(slug):
    k, t, l = C.TILL_PAGE[slug]
    return f'''<section class="sec grey" id="counter" aria-labelledby="posTitle">
  <div class="wrap">
    <div class="head row"><h2 class="title" id="posTitle">{e(t)}</h2><div><p class="lede">{e(l)}</p><a class="link" href="repair-shop-pos.html">See the POS {ARR}</a></div></div>
    {pos(k)}
    <p class="cap">Sample data. Tap an item to ring it up. The POS is on every plan, and stock levels are on Shop and Pro.</p>
  </div>
</section>
''' + pos_data((k,))


def pos_page():
    pick = "".join(f'<button type="button" data-till="{k}" aria-pressed="{"true" if k == "phone" else "false"}">{n}</button>' for k, n in C.TILL_SHOP.items())
    feats = "".join(f'<li><h3>{e(f[0])}{f" <span class=tag>{f[2]}</span>" if len(f) > 2 else ""}</h3><p>{e(f[1])}</p></li>' for f in C.POS_FEATS)
    phone = f'''<div class="po-ph"><div class="ph"><div class="ph-s"><div class="po-h"><b>Sale</b><span>3 items</span></div><div class="po-c"><i class="av c" aria-hidden="true">C</i><p><b>Chris</b><span>(555) 010-0142</span></p></div><ul class="po-ls">{sale_lines(live=False)}</ul><div class="po-f"><p class="po-tot"><span>Total</span><b>$332</b></p><div class="po-w"><span class="on">Cash</span><span>Card</span><span>Bank</span></div><p class="ubtn po-go">Charge $332</p></div></div></div></div>'''
    page("repair-shop-pos", phead("Repair shop POS software for the repair and the&nbsp;retail.", "One till for parts, labor and whatever is on the shelf. Each sale stays with the customer and their repairs, so nothing gets typed twice.", cls="wide pos-top") + f'''<section class="sec tight" aria-labelledby="tryTitle"><div class="wrap">
    <div class="po-bar"><h2 id="tryTitle">Try it with your trade</h2><div class="bill po-pick" role="group" aria-label="Trade" id="poPick">{pick}</div></div>
    {pos()}<p class="cap">Sample data. Tap items, take the cash and see the change.</p></div></section>
''' + pos_data() + f'''<section class="sec grey" aria-labelledby="painTitle"><div class="wrap"><div class="head"><h2 class="title" id="painTitle">You've heard these at your counter.</h2><p class="lede">Here is what the till does about each one.</p></div>{pains(C.POS_PAIN + C.POS_MORE)}</div></section>
<section class="sec" aria-labelledby="poPhT"><div class="wrap two-col po-two"><div class="copy"><h2 class="title" id="poPhT">Busy at the front? Take the sale on a phone.</h2><p class="lede">The same counter fits a phone screen. Add the item, take the money and send the receipt from wherever the customer is standing.</p><div class="ctas">{TRY}{DEMO}</div></div>{phone}</div></section>
<section class="sec tight" aria-labelledby="poFT"><div class="wrap two-col top"><div><h2 class="title stick" id="poFT">Everything a counter needs.</h2></div><ul class="feats">{feats}</ul></div></section>
''' + calc() + trades(lead=False) + faq(C.POS_FAQ + [C.MOVE], "Repair shop POS, answered.") + end())


def extras():
    """The files search engines, phones and AI assistants read."""
    day = datetime.date.today().isoformat()
    w = lambda f, t: open(os.path.join(OUT, f), "w", encoding="utf-8").write(t)
    w("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(f"  <url><loc>{SITE}{p}</loc><lastmod>{day}</lastmod></url>\n" for p, _, _ in C.SEO.values()) + "</urlset>\n")
    w("robots.txt", ("User-agent: *\nAllow: /\nDisallow: /tools/\nDisallow: /src/\n\n" if LIVE else "User-agent: *\nDisallow: /\n\n") + f"Sitemap: {SITE}sitemap.xml\n")
    icons = [{"src": f"{A}brand/teckli-{n}.png", "sizes": s, "type": "image/png", "purpose": p} for n, s, p in (("icon-192", "192x192", "any"), ("icon-512", "512x512", "any"), ("maskable-512", "512x512", "maskable"))]
    w("site.webmanifest", json.dumps({"name": "Teckli", "short_name": "Teckli", "start_url": "/", "display": "standalone", "background_color": "#ffffff", "theme_color": "#1a55dc", "icons": icons}, indent=2) + "\n")
    w("llms.txt", read("llms.txt").replace("{{PAGES}}", "\n".join(f"- {t.split(' | ')[0]}: {SITE}{p}" for p, t, _ in C.SEO.values())))
    home = open(os.path.join(OUT, "index.html"), encoding="utf-8").read()
    lost = re.sub(r'<main id="main">.*?</main>', lambda m: '<main id="main">' + phead("That page isn't here.", "It may have moved, or the address has a typo. Everything is a click away from the home page.", ctas=False, cls="wide") + '<section class="sec tight"><div class="wrap"><ul class="links"><li><a href="/"><b>Home</b>' + ARR + '</a></li><li><a href="/product/"><b>Product tour</b>' + ARR + '</a></li><li><a href="/pricing/"><b>Pricing</b>' + ARR + "</a></li></ul></div></section></main>", home, flags=re.S)
    lost = re.sub(r'<script type="application/ld\+json">.*?</script>\n|<link rel="(canonical|alternate)"[^>]*>\n?|<meta property="og:[^>]*>\n|<meta name="(description|twitter:card)"[^>]*>\n', "", lost, flags=re.S)
    lost = re.sub(r"<title>.*?</title>", "<title>Page not found | Teckli</title>", lost).replace("index, follow, max-image-preview:large", "noindex").replace('class="p-index"', 'class="p-404"')
    w("404.html", lost)


def prices_agree():
    """The prices are written in a few places. Stop the build if they drift from site.config.js, which the app's billing is tested against."""
    cfg = open(os.path.join(OUT, "site.config.js"), encoding="utf-8").read()
    for plan, m in re.findall(r'id: "(\w+)".*?monthly: (\d+)', cfg, flags=re.S):
        js = {"solo": 'plan("Solo", %s,', "shop": 'plan("Shop", %s,', "pro": 'plan("Pro", %s,'}[plan] % m
        assert js in read("teckli.js"), f"teckli.js: {plan} is not ${m}"
        assert f'data-m="{m}"' in read("sections/pricing.html"), f"pricing.html: {plan} is not ${m}"


def check_files():
    """Every picture, font and script a page points to has to exist."""
    need = set()
    for d, _, fs in os.walk(OUT):
        if os.path.relpath(d, OUT).split(os.sep)[0] in ("src", "tools"):
            continue
        for f in fs:
            if f.endswith((".html", ".webmanifest")):
                t = open(os.path.join(d, f), encoding="utf-8").read().replace(SITE, "/")
                near = re.findall(r'(?:src|srcset)="(?!/|https:|data:)[^"]+"', t)
                assert not near, f"{f}: picture addresses must start with /: {near[:3]}"
                need |= set(re.findall(r'[" (,](/[\w./-]+\.(?:webp|jpg|png|svg|css|js|woff2|webmanifest))', t))
    need |= {A + "photos/" + n + ".webp" for n in re.findall(r'"([\w-]+-(?:540|600|960|1280))"', read("teckli.js"))}
    need |= {A + n for n in re.findall(r"url\(([\w./-]+)\)", read("teckli.css"))}
    gone = sorted(n for n in need if not os.path.exists(OUT + n))
    assert not gone, f"missing files: {gone}"


def main():
    prices_agree()
    for kind in VER:
        open(os.path.join(OUT, "assets", "teckli." + kind), "w", encoding="utf-8").write(read("teckli." + kind))
    home = sec("hero").replace("{{TCHIPS}}", tchips()) + strip() + both() + pieces() + pos_home() + reports("phone") + trades() + switching_home() + calc() + faq(C.FAQ) + end() + pitches() + samples()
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
    tour = re.sub(r'\s*<p class="after">.*?</p>', "", sec("tour"), flags=re.S).replace("<h3>Quick POS</h3>", '<h3><a class="inl" href="repair-shop-pos.html">Quick POS</a></h3>')
    page("product", phead("Everything between “it's broken” and “all done”.", "Intake, estimates, approvals, parts, people and payments, on one screen your whole shop can read.", cls="wide") + sec("flow") + sec("app") + sec("problems") + sec("day") + draft + sec("reports") + tour + more + end(item="iPhone\u00a014\u00a0Pro"))

    pr = sec("pricing").replace('<div class="plans" id="plans">', '<h2 class="vh">Plans</h2><div class="plans" id="plans">').replace('<h2 class="title" id="priceTitle">Three plans, from $29 a month.</h2>', '<h1 class="title" id="priceTitle">Three plans, from $29 a month.</h1>')
    page("pricing", pr + calc() + table() + faq(C.FAQ + C.FAQ_MORE, "Every question, answered.", more=False) + end())

    steps = [("Send us what you have", "An export from your current system, or the spreadsheets you keep. If you work on paper, start with your next job."), ("We bring it across", "Customers, devices and stock, as part of getting you started. It's free on every plan."), ("Take your first job", "You don't have to wait for the move. Sign up and check in a job the same day.")]
    st = "".join(f"<li><h3>{e(a)}</h3><p>{e(b)}</p></li>" for a, b in steps)
    comp = "".join(f'<li><a href="vs-{s}.html"><b>Teckli and {n}</b>{ARR}</a></li>' for n, s in [("RepairDesk", "repairdesk"), ("RepairShopr", "repairshopr"), ("Shopmonkey", "shopmonkey"), ("Tekmetric", "tekmetric"), ("Orderry", "orderry")])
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
    for k in C.PLACES:
        place(k)
    ticket()
    pricer()
    pos_page()
    support.build(sys.modules[__name__])
    extras()


main()
check_files()
print("built", len(C.SEO), "pages")
