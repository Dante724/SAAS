"""The supporting pages: comparisons, the buying guide, several locations, what's new, privacy and terms.

Competitor facts and the guide live in tools/compare_pages.py, the legal text in tools/legal/, and the
changelog cards in sections/changelog-*.cards.html. This file only lays them out in the site's design.
"""
import html, os, re, sys
import content as C

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import compare_pages as D  # noqa: E402

LEGAL_DATE = "19 October 2026"
e = lambda s: html.escape(s, quote=False)
q = lambda s: html.escape(s, quote=True)

VS = [(x["slug"], x["name"]) for x in D.COMPETITORS]
CRUMB = {"compare": "Compare", "guide": "Guides", "multi-location": "Multi-location repair shop software", "changelog": "What's new", "privacy": "Privacy policy", "terms": "Terms of service", **{"vs-" + s: "Teckli vs " + n for s, n in VS}}

C.SEO.update({
    "compare": ("compare/", "Repair Shop Software Alternatives, Compared | Teckli", "Teckli compared with RepairDesk, RepairShopr, Shopmonkey, Tekmetric and Orderry: prices, approvals, trades and trials, from each vendor's own site."),
    "guide": ("guides/choose-repair-shop-software/", D.GUIDE["title"], D.GUIDE["desc"]),
    "multi-location": ("multi-location-repair-shop-software/", "Multi-Location Repair Shop Software | Teckli", "Repair shop software for several locations: one login, shared customers, stock per site and a flat price for each extra location, from $49 a month."),
    "changelog": ("changelog/", "What's New in Teckli | Product Updates", "What changed in Teckli and what is coming next: updates to jobs, inquiries, reports, stock and the phone app, listed by month in plain words."),
    "privacy": ("privacy/", "Privacy Policy | Teckli", "What Teckli collects on this website and in the app, why we use it, who processes it for us, and the choices you have."),
    "terms": ("terms/", "Terms of Service | Teckli", "The agreement between Teckli and the shops that use it: accounts, the free trial, plans and billing, cancelling, your data and acceptable use."),
    **{"vs-" + x["slug"]: (f"compare/teckli-vs-{x['slug']}/", x["title"], x["desc"]) for x in D.COMPETITORS},
})


def build(B):
    """B is the build module: its page(), phead(), faq() and the rest."""
    arr, two = B.ARR, lambda i, title, lede, body, cls="sec": f'<section class="{cls}" aria-labelledby="{i}"><div class="wrap two-col top"><div><h2 class="title stick" id="{i}">{title}</h2>{f"<p class=lede>{lede}</p>" if lede else ""}</div>{body}</div></section>\n'
    links = lambda rows: '<ul class="links">' + "".join(f'<li><a href="{u}"><b>{e(t)}</b>{arr}</a></li>' for t, u in rows) + "</ul>"
    eyebrow = '<a href="compare.html">Compare</a>'

    # ── comparisons ──
    cards = "".join(f'<li><a href="vs-{x["slug"]}.html"><h2>Teckli vs {x["name"]}{arr}</h2><p>{e(x["about"])}</p><dl><div><dt>{x["name"]}</dt><dd>{e(x["rows"][0][2])}</dd></div><div><dt>Teckli</dt><dd>{e(x["rows"][0][1])}</dd></div></dl></a></li>' for x in D.COMPETITORS)
    B.page("compare", B.phead("Repair shop software alternatives, compared", "How Teckli compares with the systems shops ask us about most. Prices, approvals, trades and trials come from each vendor's own website.", cls="wide") + f'''<section class="sec first" aria-label="Comparisons"><div class="wrap"><ul class="vs">{cards}</ul><p class="cap">Checked {D.CHECKED}. Prices and features change, so check each vendor's site for current terms.</p></div></section>
''' + two("gTitle", "Not sure what to look for?", "", links([("How to choose repair shop software", "guide.html"), ("Every Teckli price", "pricing.html")]), "sec grey") + B.end())

    for x in D.COMPETITORS:
        n = x["name"]
        rows = "".join(f'<tr><th scope="row">{e(k)}</th><td data-col="Teckli">{e(a)}</td><td data-col="{q(n)}">{e(b)} <a class="inl" href="{q(u)}" rel="nofollow noopener" target="_blank" aria-label="Source for {q(k.lower())}, on {q(n)}\'s site">Source</a></td></tr>' for k, a, b, u in x["rows"])
        ul = lambda items: "<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>"
        qa = [(f"Is Teckli cheaper than {n}?", f"Going by published prices as of {D.CHECKED}: Teckli starts at $29 a month (Solo, up to 2 people), or $69 for 4 people on Shop. {n}'s published starting price is {x['rows'][0][2][0].lower() + x['rows'][0][2][1:] if x['rows'][0][2].startswith('From') else x['rows'][0][2]}. Compare what your whole team would pay, including extra people and locations."),
              (f"What is a good alternative to {n}?", f"It depends on your trade and team. Teckli is an alternative to {n} for {x['alt_for']}: published prices from $29 a month, a 14-day free trial with no card, and free data migration. This page also lists where {n} may suit you better."),
              (f"Can I switch from {n} to Teckli?", f"Yes. Send an export from {n} or your spreadsheets and we bring customers, devices or vehicles and stock across, free on every plan. You can take your first job the day you sign up."),
              (f"Where do these {n} details come from?", f"From {n}'s own public website, checked on {D.CHECKED}. Prices and features change, so check their site for current terms.")]
        B.page("vs-" + x["slug"], B.phead(f"Teckli vs {n}", x["lead"], eyebrow=eyebrow, cls="wide") + f'''<section class="sec first" aria-labelledby="vTitle"><div class="wrap"><div class="head"><h2 class="title" id="vTitle">Side by side, by the published facts.</h2><p class="lede">Everything in the {n} column comes from their own website on {D.CHECKED}. Follow each source for current terms.</p></div>
<div class="wt vst"><table><thead><tr><th scope="col"><span class="vh">What to compare</span></th><th scope="col">Teckli</th><th scope="col">{n}</th></tr></thead><tbody>{rows}</tbody></table></div><p class="cap">{e(D.TEKLY_PRICES)}</p></div></section>
<section class="sec grey" aria-labelledby="fitTitle"><div class="wrap"><div class="head"><h2 class="title" id="fitTitle">Which one suits your shop?</h2></div><div class="fits"><div><h3>{n} may suit you better if</h3>{ul(x["them_fits"])}</div><div><h3>Teckli may suit you better if</h3>{ul(x["tekly_fits"])}</div></div></div></section>
''' + B.faq(qa, f"Switching from {n}.") + two("oTitle", "Other comparisons.", "", links([("Teckli vs " + m, f"vs-{s}.html") for s, m in VS if s != x["slug"]] + [("How to choose repair shop software", "guide.html")]), "sec grey") + B.end())

    # ── the guide ──
    G = D.GUIDE
    steps = "".join(f'<li id="s{i}"><h3>{e(t)}</h3><p>{e(b)}</p></li>' for i, (t, b, _) in enumerate(G["sections"], 1))
    B.page("guide", B.phead(e(G["h1"]), G["lead"], eyebrow="Guide, about 5 minutes", cls="wide") + two("ckTitle", "The checklist.", "Eight things to check, in the order you'll meet them. Ask every vendor to show you, not tell you.", f'<ol class="feats one steps">{steps}</ol>', "sec") + two("cpTitle", "Comparing specific products?", f"The published facts, side by side. Checked {D.CHECKED}.", links([("Teckli vs " + m, f"vs-{s}.html") for s, m in VS]), "sec grey") + B.faq(G["faq"], "Before you choose.") + B.end())

    # ── several locations ──
    one = [("One customer list", "Customers, jobs and history are shared, so a repeat customer is known at every counter."), ("A team that travels", "Shop's 4 team members and Pro's 8 are shared across your locations."), ("Stock per site", "Each location keeps its own stock, bins and serial numbers. Pro moves stock between them."), ("Numbers for each location", "Profit per job, per technician and per location, with roles that limit who sees what.")]
    cost = "".join(f'<tr><th scope="row">{n} location{"s" if n > 1 else ""}</th><td>${69 + 49 * (n - 1)} a month</td><td>${129 + 79 * (n - 1)} a month</td></tr>' for n in (1, 2, 3, 5))
    qa = [("How is multi-location pricing worked out?", "You pay for the first location on your plan, then a flat price for each extra one: Shop is $69 a month plus $49 per extra location, Pro is $129 a month plus $79 per extra location. Solo covers one location."),
          ("Can my team work at more than one location?", "Yes. Team members are shared across all your locations: 4 on Shop and 8 on Pro, and each extra person is $6 a month."),
          ("Can I move stock between locations?", "Every location on Shop and Pro keeps its own stock, bins and serial numbers. Transfers between locations are on Pro."),
          ("Can each location run a different trade?", "Not yet. Your account uses one trade template across all its locations. The general template suits shops with a mix of repairs."),
          ("Can I see each location's numbers separately?", "Yes. Reports show profit per job, per technician and per location, and roles limit who sees what. Reports are on Shop and Pro."),
          ("What if I have ten or more locations?", "Shop and Pro add locations at the same flat price, as many as you need. Franchises, depots and fleets can ask us about custom terms.")]
    B.page("multi-location", B.phead("Multi-location repair shop software", "Two counters across town, or a depot and a storefront. Run every location in one account, with one login.", f'<div class="phead-pic">{B.img("workshop-garage-960", "A workshop with tools along the wall", lazy=False)}</div>') + two("lTitle", "Every location, one login.", "Add a location when you open one. The owner sees the whole business, and each counter sees its own work.", '<ul class="feats">' + "".join(f"<li><h3>{a}</h3><p>{b}</p></li>" for a, b in one) + "</ul>") + two("tTitle", "A flat price for each extra location.", "No setup fee and no contract. Shop includes 4 people and Pro 8, shared across every location.", f'<div class="wt"><table><thead><tr><th scope="col"><span class="vh">Locations</span></th><th scope="col">Shop</th><th scope="col">Pro</th></tr></thead><tbody>{cost}</tbody></table></div>', "sec grey") + B.calc().replace("sec tight", "sec", 1) + B.trades(lead=False) + B.faq(qa, "Several locations, answered.") + B.end())

    # ── what's new ──
    def news(f):
        t = open(os.path.join(ROOT, "src", "sections", f), encoding="utf-8").read()
        out = ""
        for card in re.findall(r"<article.*?</article>", t, flags=re.S):
            h, p = (re.search(rf"<{x}>(.*?)</{x}>", card, flags=re.S)[1] for x in ("h3", "p"))
            p += " <b>Rolling out.</b>" if "Rolling out" in card else ""
            out += f"<li><h3>{h}</h3><p>{p}</p><ul>{''.join(re.findall(r'<li>.*?</li>', card, flags=re.S))}</ul></li>"
        return f'<ul class="feats news">{out.replace(" — ", ", ").replace("—", ", ")}</ul>'
    B.page("changelog", B.phead("What's new in Teckli", "We ship in small steps and say what changed. Anything under “Coming soon” is built and being tested.", ctas=False, cls="wide") + two("soonT", "Coming soon.", "In final testing.", news("changelog-soon.cards.html"), "sec first") + two("octT", "October 2026.", "Shipped, except where marked “Rolling out”.", news("changelog-oct.cards.html"), "sec grey") + B.end())

    # ── legal ──
    for k, lede in (("privacy", "What we collect, why, and the choices you have."), ("terms", "The agreement between Teckli and your shop.")):
        body = open(os.path.join(ROOT, "tools", "legal", k + ".html"), encoding="utf-8").read().replace('class="link"', 'class="inl"')
        B.page(k, B.phead(CRUMB[k], lede, ctas=False, cls="wide") + f'<section class="sec first"><div class="wrap"><div class="doc"><p class="doc-d">Last updated {LEGAL_DATE}</p>{body}</div></div></section>\n')
