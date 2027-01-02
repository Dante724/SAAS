/* Teckli website. No libraries, no requests. Every page is complete without this file.
   Each part() belongs to one section and runs only on pages that have it. It sets up the
   controls, then returns the motion for that section, which starts when motion is on. */
(() => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  let still = matchMedia("(prefers-reduced-motion: reduce)").matches, moving = !still;
  const usd = n => "$" + n.toFixed(2);
  const pressed = (b, on) => b.setAttribute("aria-pressed", on);
  const isOn = b => b.getAttribute("aria-pressed") === "true";
  const status = (el, s, t) => { const flip = el.textContent !== t; el.dataset.s = s; el.textContent = t; if (flip && moving) el.animate([{ transform: "rotateX(-90deg)" }, { transform: "none" }], { duration: 380, easing: "cubic-bezier(.16,1,.3,1)" }); };
  document.documentElement.classList.add("js");

  /* ── Demo form, menu ── */
  $("#yr").textContent = new Date().getFullYear();
  const demo = $("#demo"), form = $("#demoForm"), ok = $("#demoOk");
  $$("[data-demo]").forEach(b => b.addEventListener("click", () => { form.hidden = false; ok.hidden = true; demo.showModal(); }));
  $("[data-close]").addEventListener("click", () => demo.close());
  demo.addEventListener("click", e => { if (e.target === demo) demo.close(); });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const go = $("[type=submit]", form); go.disabled = true;
    const sent = await TeklyLead.send(Object.fromEntries(new FormData(form)), "demo-form");
    go.disabled = false;
    ok.textContent = sent === "sent" ? "Thanks. We'll email you to find a time." : `Your email app should open with the request ready to send. If it doesn't, write to ${TEKLY_SITE.demoEmail}.`;
    if (sent === "sent") form.reset();
    form.hidden = true; ok.hidden = false;
  });
  const menu = $("#menuBtn"), nav = $("#nav");
  const setMenu = on => { nav.classList.toggle("on", on); menu.setAttribute("aria-expanded", on); };
  menu.addEventListener("click", () => setMenu(menu.getAttribute("aria-expanded") !== "true"));
  nav.addEventListener("click", e => e.target.closest("a") && setMenu(false));
  addEventListener("keydown", e => { if (e.key === "Escape" && nav.classList.contains("on")) { setMenu(false); menu.focus(); } });

  const A = document.documentElement.dataset.assets, photo = n => A + "photos/" + n + ".webp";
  const parts = [], part = (sel, set) => { const el = $(sel); if (!el) return; const play = set(el); if (play) parts.push(play); };
  const seenOnce = (el, at = .3) => { if (still || !("IntersectionObserver" in window)) return el.classList.add("play"); new IntersectionObserver((es, o) => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add("play"); o.disconnect(); } }), { threshold: at }).observe(el); };
  const onceEls = [];

  let mbHook = () => {}, tillHook = () => {}, tillTrade = null;
  /* ══ Motion ══════════════════════════════════════════════════════════════
     Scenes run on their own while they are on screen, and loop.
     A click or key press inside a scene hands it to the visitor for good.
     The round button pauses everything. Devices that ask for less motion start
     with everything still, and the same button turns it on. */
  const OUT = "cubic-bezier(.16,1,.3,1)", IO = "cubic-bezier(.6,0,.2,1)";
  const scenesOn = []; let live = [];
  const an = (el, from, delay = 0, dur = 600, ease = OUT) => { const a = el.animate([from, {}], { duration: dur, delay, easing: ease, fill: "backwards" }); live.push(a); if (live.length > 200) live = live.filter(x => x.playState !== "finished"); return a; };
  const rise = { opacity: 0, transform: "translateY(1rem)" }, grow = { opacity: 0, transform: "scale(.6)" };
  const tween = (el, a, b, ms, f) => { const t0 = performance.now(), id = el.tw = {}; const step = t => { if (el.tw !== id) return; const k = Math.min(1, Math.max(0, (t - t0) / ms)); el.textContent = f(a + (b - a) * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(step); }; requestAnimationFrame(step); };
  const scene = (view, zone, run, rest = () => {}, at = .3) => {
    let tok = 0, seen = false, held = false;
    const s = {
      go() { const my = ++tok; if (!seen || held || !moving) return; run(ms => new Promise(r => setTimeout(() => my === tok && r(), ms))); },
      stop() { tok++; rest(); }, get held() { return held; },
    };
    new IntersectionObserver(es => { const on = es[es.length - 1].isIntersecting; if (on === seen) return; seen = on; on ? s.go() : s.stop(); }, { threshold: at }).observe(view);
    const take = e => { if (!e.isTrusted || held || (e.type === "keydown" && e.key === "Tab")) return; held = true; s.stop(); };
    zone.forEach(z => { z.addEventListener("pointerdown", take); z.addEventListener("keydown", take); });
    scenesOn.push(s); return s;
  };
  /* A named cursor that walks to a control and presses it */
  const actor = (box, name) => {
    const c = document.createElement("div"); c.className = "cur"; c.setAttribute("aria-hidden", "true"); c.innerHTML = `<svg viewBox="0 0 20 22"><path d="M2 1.500l15.500 9.200-7 1.700-3.800 6.400z"/></svg><span></span>`; box.append(c);
    const put = (x, y) => { c.style.transform = `translate(${x}px,${y}px)`; };
    return {
      name(n) { c.lastChild.textContent = n; }, hide() { c.style.opacity = 0; },
      async press(w, el, fx = .6) {
        const b = box.getBoundingClientRect(), r = el.getBoundingClientRect();
        if (c.style.opacity !== "1") { c.classList.remove("move"); put(Math.min(b.width - 90, r.right - b.left + 10), r.bottom - b.top + 90); c.getBoundingClientRect(); c.classList.add("move"); c.style.opacity = 1; }
        put(Math.min(b.width - 80, r.left - b.left + r.width * fx), r.top - b.top + r.height * .55); await w(880);
        el.animate([{}, { transform: "scale(.96)" }, {}], { duration: 240 }); await w(150);
      },
    };
  };
  const bar = host => { const i = document.createElement("i"); i.className = "pb"; host.append(i); return ms => { i.getAnimations().forEach(a => a.cancel()); if (ms) i.animate([{ transform: "scaleX(0)", opacity: 1 }, { transform: "scaleX(1)", opacity: 1 }], { duration: ms }); }; };

  /* ── Home hero: pick a trade, the home screen becomes that shop ── */
  part(".hero.lux", () => {
    const T = {
      phone: { shop: "phone shop", pic: "iphone-mat-600", item: "iPhone\u00a014\u00a0Pro", pay: 482, ok: "Screen and charging port", done: "MacBook battery", a: "Parts", b: "Labor" },
      car: { shop: "garage", pic: "mechanic-stool-600", item: "2019 Honda CR-V", pay: 429, ok: "Front pads and rotors", done: "Ford F-150 service", a: "Parts", b: "Labor" },
      washer: { shop: "appliance shop", pic: "washer-600", item: "Front-load washer", pay: 220, ok: "Drain pump and shocks", done: "Dryer belt", a: "Parts", b: "Labor" },
      engine: { shop: "small engine shop", pic: "generator-yard-600", item: "Portable generator", pay: 184, ok: "Carburetor clean", done: "Push mower tune-up", a: "Labor", b: "Parts" },
      boat: { shop: "boatyard", pic: "boat-engine-600", item: "19 ft center console", pay: 417, ok: "Fuel system service", done: "Outboard impeller", a: "Labor", b: "Parts" },
      suit: { shop: "tailor", pic: "tailor-fitting-1280", pos: "50% 54%", item: "Two-piece suit", pay: 103, ok: "Sleeves and jacket sides", done: "Wedding dress hem", a: "Alterations", b: "Fabric" },
      watch: { shop: "watch bench", pic: "watch-bench-1280", item: "Steel wristwatch", pay: 260, ok: "Movement service", done: "Crystal and gaskets", a: "Labor", b: "Parts" },
    };
    const keys = Object.keys(T); let k = "phone", picked = false, story = null;
    const dtabs = $$(".dtabs button"), views = $$(".dv"), chips = $$(".tchip"), box = $("#dash"), dash = $(".dash"), spot = $("#spot"), badge = $("#badge img");
    const money = n => "$" + Math.round(n).toLocaleString("en-US");
    const openView = (i, focus) => {
      dtabs.forEach((t, n) => { t.setAttribute("aria-selected", n === i); t.tabIndex = n === i ? 0 : -1; views[n].hidden = n !== i; views[n].classList.toggle("play", n === i); });
      if (focus) dtabs[i].focus({ preventScroll: true });
      if (moving) $$(".ring b", views[i]).forEach(b => { const n = +b.dataset.n, pc = b.textContent.includes("%") ? "%" : "", t0 = performance.now(), id = b.run = {}; const step = t => { if (b.run !== id) return; const q = Math.min(1, Math.max(0, (t - t0) / 1300)); b.textContent = Math.round(n * (1 - Math.pow(1 - q, 3))) + pc; if (q < 1) requestAnimationFrame(step); }; requestAnimationFrame(step); });
    };
    dtabs.forEach((t, i) => {
      t.addEventListener("click", () => openView(i));
      t.addEventListener("keydown", e => { const n = { ArrowRight: i + 1, ArrowLeft: i + 2, Home: 0, End: 2 }[e.key]; if (n !== undefined) { e.preventDefault(); openView(n % 3, true); } });
    });

    /* Each sample shop is a different size: every dollar on the home screen scales, axis and all */
    const JOBS = JSON.parse($("#jobs").textContent), size = () => JOBS[k].size, todoB = $$("#v0 .need li"), dollars = [];
    { const tw = document.createTreeWalker(dash, NodeFilter.SHOW_TEXT); while (tw.nextNode()) { const x = tw.currentNode; if (/\$\d/.test(x.data) && !x.parentElement.closest(".num")) dollars.push([x, x.data]); } }
    const scaled = s => s.replace(/\$([\d,.]*\d)(k?)/g, (_, d, u) => { const v = d.replace(/,/g, "") * size(); return "$" + (u ? +v.toFixed(d.includes(".") || v % 1 ? 1 : 0) + "k" : Math.round(v).toLocaleString("en-US")); });
    const sales = (up = 0) => { const s = $("#dSales"); s.tw = 0; s.textContent = money(51262 * size() + up); $("#v0 .num em").textContent = money(9423 * size() + up) + " ahead of last month"; };
    const shopWords = () => { $("b", todoB[0]).textContent = `8 ${JOBS[k].many} overdue`; $("b", todoB[2]).textContent = `7 ${JOBS[k].many} ready for pickup`; };
    /* The rest of the page: phone story, work order and reports */
    const follow = n => {
      tillTrade = n; tillHook(n);
      const j = JOBS[n]; $$("[data-j]").forEach(e => { e.textContent = j.w[e.dataset.j]; });
      $$("img[data-jp]").forEach(e => { const [s, a] = j.pics[e.dataset.jp]; e.src = s; e.alt = a; });
      const r = $(`template[data-rep=${n}]`).content.children; $$(".rep-s").forEach((f, i) => { f.innerHTML = r[i].innerHTML; });
    };
    const setTrade = n => {
      k = n; const t = T[n]; dollars.forEach(([x, s]) => { x.data = scaled(s); }); sales(); shopWords();
      chips.forEach(c => pressed(c, c.dataset.trade === n));
      $$("[data-w=a]").forEach(e => { e.textContent = t.a; }); $$("[data-w=b]").forEach(e => { e.textContent = t.b; });
      $("#dHead").textContent = `Sales are up 23% this month, mostly from ${t.a.toLowerCase()}.`; $("#dShop").textContent = `Sample ${t.shop}`;
      const src = photo(t.pic);
      if (badge.getAttribute("src") !== src) { badge.src = src; badge.style.objectPosition = t.pos || ""; if (moving) badge.parentElement.animate([{ transform: "scale(.5) rotate(-25deg)", opacity: 0 }, {}], { duration: 700, easing: "cubic-bezier(.16,1,.3,1)" }); }
    };
    /* Their trade, their pitch and their questions. Only when a visitor picks, never on the self-playing tour */
    const pitch = (n, show) => {
      const t = $(`template[data-pitch=${n}]`), line = $("#heroTitle .ln"), sub = $(".hero-sub"), list = $("#faq .faq"), link = $("#tradeLink"); if (!t) return;
      const d = t.dataset, w = d.h.split("|"); $$(".w", line).forEach((e, i) => { e.textContent = w[i]; });
      sub.textContent = d.s; link.hidden = false; link.href = d.l; link.innerHTML = `${d.n} <svg class="arr" aria-hidden="true"><use href="#arr"/></svg>`;
      follow(n); $("#faqTitle").textContent = d.t; list.replaceChildren(t.content.cloneNode(true));
      if (show && moving) [line, sub, link].forEach((e, i) => e.animate([{ opacity: 0, transform: "translateY(.75rem)" }, {}], { duration: 600, delay: i * 70, fill: "backwards", easing: "cubic-bezier(.16,1,.3,1)" }));
      try { sessionStorage.setItem("teckli-trade", n); } catch (e) { /* private mode */ }
    };
    chips.forEach(c => c.addEventListener("click", () => { picked = true; setTrade(c.dataset.trade); pitch(k, true); if (story && !story.held) { story.stop(); openView(0); story.go(); } }));
    let last = null; try { last = sessionStorage.getItem("teckli-trade"); } catch (e) { /* private mode */ }
    if (T[last]) { picked = true; setTrade(last); pitch(last); }
    openView(0);

    return () => {
      const me = actor(box, "Alex"), shown = e => e && e.getClientRects().length > 0, tb = {}; chips.forEach(c => { tb[c.dataset.trade] = bar(c); });
      const ov = $("#v0"), todo = $$(".need li", ov), est = $("#estCard"), alex = $$(".tb li")[1].children;
      const keep = [...todo, $(".donut", est), $(".key", est)].map(e => [e, e.innerHTML, e.className]);
      const arc = (c, from, pc) => { const len = 2 * Math.PI * 40; c.setAttribute("stroke-dasharray", (len * pc / 100 - 1.2).toFixed(2) + " " + len.toFixed(2)); c.setAttribute("stroke-dashoffset", (-len * from / 100).toFixed(2)); };
      const setSales = sales, base = () => 51262 * size();
      const pop = e => e.animate([{}, { transform: "scale(1.16)" }, {}], { duration: 520, easing: OUT });
      const reset = () => { me.hide(); dash.classList.remove("dim"); spot.getAnimations().forEach(a => a.cancel()); spot.classList.remove("on"); keep.forEach(([e, h, c]) => { e.innerHTML = h; e.className = c; }); $$("[data-w=a]").forEach(e => { e.textContent = T[k].a; }); $$("[data-w=b]").forEach(e => { e.textContent = T[k].b; }); alex[1].textContent = "4"; alex[3].textContent = "16"; shopWords(); setSales(0); };

      /* The screen steps back and one card comes forward, fills itself in, then drops into the number it changes */
      const spotlight = async (w, title, sub, wait, end, to, who) => {
        if (!shown(to)) return false;
        const t = T[k], [im, ti, su, pi] = [$("img", spot), $("b", spot), $("em", spot), $(".spill", spot)];
        im.src = photo(t.pic); im.style.objectPosition = t.pos || ""; ti.textContent = ""; su.textContent = sub; pi.textContent = wait; pi.className = "spill";
        dash.classList.add("dim"); spot.classList.add("on");
        an(spot, { opacity: 0, transform: "translateY(2.5rem) scale(.72)" }, 0, 700); an(im, { transform: "scale(1.5)" }, 0, 900); await w(420);
        for (let i = 1; i <= title.length; i++) { ti.textContent = title.slice(0, i); await w(24); }
        me.name(who); await me.press(w, pi, .55); pi.textContent = end; pi.classList.add("ok"); pop(pi); await w(850); me.hide(); dash.classList.remove("dim");
        const a = spot.getBoundingClientRect(), b = to.getBoundingClientRect(), x = b.left + b.width / 2 - a.left - a.width / 2, y = b.top + b.height / 2 - a.top - a.height / 2;
        spot.animate([{ transform: "none", opacity: 1 }, { transform: "translateY(-.75rem) scale(1.03)", opacity: 1, offset: .25, easing: IO }, { transform: `translate(${x * .94}px,${y * .94}px) scale(.24)`, opacity: 1, offset: .9 }, { transform: `translate(${x}px,${y}px) scale(.12)`, opacity: 0 }], { duration: 950, fill: "forwards" });
        await w(880); pop(to); await w(90); spot.classList.remove("on"); spot.getAnimations().forEach(z => z.cancel()); return true;
      };
      const tick = async (w, li, text, label) => { if (!shown($("span", li))) return; await me.press(w, $("span", li)); li.className = "grn"; $("b", li).textContent = text; $("span", li).textContent = label; pop($("span", li)); await w(700); };

      let fresh = true;
      story = scene(box, [box], async w => {
        reset(); openView(0);
        if (fresh) { fresh = false; tween($("#dSales"), 0, base(), 1900, money); await w(900); }
        for (;;) {
          const t = T[k]; if (!picked) tb[k](shown(todo[0]) ? 21500 : 17500);
          await w(1700);
          if (await spotlight(w, "Payment received", t.item, "Record", usd(t.pay), $("#dSales"), "Sam")) { setSales(t.pay); tween($("#dSales"), base(), base() + t.pay, 700, money); }
          await w(800); me.name("Sam"); await tick(w, todo[0], `8 ${JOBS[k].many} reassigned`, "Done"); await tick(w, todo[2], "7 customers told", "Sent");
          me.name("Alex"); await me.press(w, dtabs[1], .55); openView(1); await w(400); me.hide(); await w(1300);
          if (await spotlight(w, t.ok, "Waiting for the customer", "Waiting", "Approved", $(".donut", est), "Chris")) {
            const c = $$("circle", est), n = $$(".key b", est); arc(c[0], 0, 63); arc(c[1], 63, 22.2); arc(c[2], 85.2, 14.8); $(".donut b", est).textContent = "63%"; n[0].textContent = "17"; n[1].textContent = "6"; pop(n[0]);
          }
          await w(900); me.name("Alex"); await me.press(w, dtabs[2], .55); openView(2); await w(400); me.hide(); await w(1000);
          if (await spotlight(w, t.done, "On Alex's bench", "In repair", "Finished", alex[3], "Alex")) { alex[3].textContent = "17"; alex[1].textContent = "3"; pop(alex[1]); }
          await w(1500); tb[k](0);
          if (!picked) setTrade(keys[(keys.indexOf(k) + 1) % keys.length]);
          reset(); openView(0); await w(300);
        }
      }, () => { Object.values(tb).forEach(b => b(0)); reset(); }, .25);
      const hero = $(".hero"), bd = $("#badge");
      hero.addEventListener("pointermove", e => { if (!moving || e.pointerType !== "mouse") return; bd.style.translate = `${(e.clientX / innerWidth - .5) * -18}px ${(e.clientY / innerHeight - .5) * -14}px`; });
    };
  });

  part("#door", () => {
    /* ── Hero: one sample job per trade ── */
    const JOBS = {
      phone: { pic: "iphone-mat-960", alt: "An iPhone taken apart on a blue repair mat", name: "Apple iPhone\u00a014\u00a0Pro", id: "WO-1042", who: ["Alex", "a"], st: ["diag", "Estimate"], q: "Dropped it in the pool. Won't charge, screen flickers.", lines: [["Liquid-damage diagnostic", 49], ["Ultrasonic board clean", 65], ["Charging port flex", 89], ["Display assembly, OEM grade", 279]] },
      car: { pic: "mechanic-stool-960", alt: "A mechanic working on the front brake of a pickup", pos: "50% 45%", name: "2019 Honda CR-V", id: "WO-1047", who: ["Jordan", "j"], st: ["parts", "Waiting parts"], q: "Grinding when I brake, and it pulls left.", lines: [["Brake inspection", 45], ["Front pads and rotors", 289], ["Caliper service", 95]] },
      boat: { pic: "boat-engine-960", alt: "A mechanic working on an outboard engine on the water", pos: "50% 35%", name: "19 ft center console", id: "WO-1056", who: ["Alex", "a"], st: ["ready", "Ready"], q: "Won't idle, and it stalls in gear.", lines: [["Engine diagnostic", 120], ["Fuel system service", 185], ["Fuel filter and water separator", 64], ["Spark plugs", 48]] },
      engine: { pic: "generator-yard-960", alt: "A portable generator with its engine exposed", name: "Portable generator", id: "WO-1051", who: ["Sam", "m"], st: ["repair", "In repair"], q: "Won't start after winter.", lines: [["Engine diagnostic", 45], ["Carburetor clean", 75], ["Spark plug and fuel filter", 28], ["Oil change", 36]] },
      suit: { pic: "tailor-fitting-1280", alt: "A tailor measuring a customer in a suit shop", pos: "50% 54%", name: "Two-piece suit", id: "WO-1060", who: ["Jordan", "j"], st: ["new", "New"], q: "The jacket is loose, and the sleeves and pants are long.", lines: [["Take in jacket sides", 45], ["Shorten sleeves", 40], ["Hem pants", 18]] },
      watch: { pic: "watch-bench-1280", alt: "A watch movement on the bench beside fine tweezers", name: "Steel wristwatch", id: "WO-1058", who: ["Sam", "m"], st: ["repair", "In repair"], q: "Loses ten minutes a day, and the glass is scratched.", lines: [["Movement service", 180], ["New crystal", 45], ["Gaskets and pressure test", 35]] },
      washer: { pic: "washer-960", alt: "A white front-loading washing machine", name: "Front-load washer", id: "WO-1063", who: ["Alex", "a"], st: ["new", "New"], q: "Won't drain, and it bangs on the spin cycle.", lines: [["Washer diagnostic", 60], ["Drain pump", 92], ["Shock absorbers, pair", 68]] },
    };
    const stage = $("#heroStage"), job = $("#heroJob"), send = $("#hjSend"), toast = $("#heroToast"), cur = $("#heroCur");
    const pickers = $$("[data-job]"); let now = $(".chip[aria-pressed=true]").dataset.job, timers = [], decoded = {};
    const wait = (ms, f) => timers.push(setTimeout(f, ms));
    const total = j => j.lines.reduce((s, l) => s + l[1], 0);
    const cell = k => $(`.bl-r[data-job=${k}] .st`);
    const place = (x, y) => { cur.style.transform = `translate(${x}px,${y}px)`; };

    const sent = () => {
      if (send.classList.contains("is-done")) return;
      send.textContent = "Sent"; send.classList.add("is-done");
      status(cell(now), "diag", "Sent");
      wait(still ? 0 : 1100, () => { toast.classList.add("on"); status(cell(now), "done", "Approved"); send.textContent = "Approved"; });
      wait(still ? 0 : 1500, () => { cur.style.opacity = 0; });
    };
    const perform = () => {
      if (still) return sent();
      const s = stage.getBoundingClientRect(), b = send.getBoundingClientRect();
      cur.classList.remove("move"); cur.style.opacity = 0; place(s.width * .62, s.height * .38); cur.getBoundingClientRect();
      cur.classList.add("move");
      wait(700, () => { cur.style.opacity = 1; place(b.left - s.left + b.width * .78, b.top - s.top + b.height * .72); });
      wait(1750, () => send.classList.add("press"));
      wait(1900, () => { send.classList.remove("press"); sent(); });
    };
    /* The chip's photo flies across into the work order */
    const fly = (k, to) => {
      const from = $(`.chip[data-job=${k}] img`), home = $("#door"); job.classList.remove("fly"); if (!moving || !from) return;
      const h = home.getBoundingClientRect(), a = from.getBoundingClientRect(), b = to.getBoundingClientRect(), g = from.cloneNode();
      g.className = "flyer"; Object.assign(g.style, { left: b.left - h.left + "px", top: b.top - h.top + "px", width: b.width + "px", height: b.height + "px", objectPosition: JOBS[k].pos || "50% 50%" });
      home.append(g); job.classList.add("fly");
      g.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px) scale(${a.width / b.width},${a.height / b.height})`, opacity: .9 }, { transform: "none", opacity: 1, offset: .8 }, { transform: "none", opacity: 0 }], { duration: 900, easing: "cubic-bezier(.6,0,.2,1)" }).finished.finally(() => g.remove());
    };
    const show = async k => {
      const j = JOBS[k]; timers.forEach(clearTimeout); timers = [];
      Object.keys(JOBS).forEach(x => status(cell(x), ...JOBS[x].st));
      now = k; status(cell(k), "diag", "Estimate"); pickers.forEach(b => pressed(b, b.dataset.job === k));
      toast.classList.remove("on"); cur.classList.remove("move"); cur.style.opacity = 0;
      const pic = $("#hjPic"), src = photo(j.pic);
      if (!decoded[k]) { const i = new Image(); i.src = src; try { await i.decode(); } catch {} decoded[k] = 1; if (now !== k) return; }
      fly(k, pic.parentElement);
      pic.src = src; pic.alt = j.alt; pic.style.objectPosition = j.pos || "";
      $("#hjName").textContent = j.name; $("#hjId").textContent = j.id + " · Chris"; $("#hjQ").textContent = `“${j.q}”`;
      $("#hjWho").innerHTML = `<i class="av ${j.who[1]}">${j.who[0][0]}</i><span>${j.who[0]}</span>`; $("#curName").textContent = j.who[0];
      $("#hjLines").innerHTML = j.lines.map((l, n) => `<li style="--n:${n}"><span>${l[0]}</span><b>${usd(l[1])}</b></li>`).join("");
      $("#toastSum").textContent = $("#hjSum").textContent = usd(total(j));
      send.textContent = "Send to Chris"; send.classList.remove("is-done", "press");
      job.classList.remove("swap"); void job.offsetWidth; job.classList.add("swap");
      wait(500, perform);
    };
    pickers.forEach(b => b.addEventListener("click", () => show(b.dataset.job)));
    send.addEventListener("click", () => { if (send.classList.contains("is-done")) return; timers.forEach(clearTimeout); timers = []; cur.style.opacity = 0; sent(); });
    if (still) wait(0, perform);
    return () => {
    /* Every trade takes a turn */
    const order = ["phone", "car", "boat", "washer", "engine", "suit", "watch"], bars = {}; $$(".chip").forEach(c => bars[c.dataset.job] = bar(c));
    let first = true; const rows = () => $$(".bl-r");
    scene($("#door"), [$("#chips"), $("#heroList"), send], async w => {
      job.setAttribute("aria-live", "off");
      if (first) { first = false; bars[now](6600); await w(1500); timers.forEach(clearTimeout); timers = []; perform(); await w(5100); }
      for (;;) {
        bars[now](0); const k = order[(order.indexOf(now) + 1) % order.length]; show(k); bars[k](6400);
        await w(4400); const o = rows().find(r => r.dataset.job !== k && $(".st", r).textContent === "In repair"); if (o) status($(".st", o), "ready", "Ready");
        await w(2000);
      }
    }, () => { Object.values(bars).forEach(b => b(0)); job.setAttribute("aria-live", "polite"); }, .25);
    };
  });

  part("#flow", () => {
    /* ── Job flow tabs ── */
    const tabs = $$("[data-tabs] [role=tab]"), panels = tabs.map(t => $("#" + t.getAttribute("aria-controls")));
    const thumb = document.createElement("i"); thumb.className = "thumb"; $("[data-tabs]").prepend(thumb);
    const setThumb = i => { thumb.style.width = tabs[i].offsetWidth + "px"; thumb.style.transform = `translateX(${tabs[i].offsetLeft}px)`; };
    const openTab = (i, focus) => {
      const was = tabs.find(t => t.getAttribute("aria-selected") === "true"), dx = was ? was.offsetLeft - tabs[i].offsetLeft : 0;
      tabs.forEach((t, n) => { t.setAttribute("aria-selected", n === i); t.tabIndex = n === i ? 0 : -1; panels[n].hidden = n !== i; panels[n].classList.toggle("play", n === i); });
      if (focus) tabs[i].focus({ preventScroll: true });
      if (dx && moving) thumb.animate([{ transform: `translateX(${tabs[i].offsetLeft + dx}px)` }, { transform: `translateX(${tabs[i].offsetLeft}px)` }], { duration: 480, easing: "cubic-bezier(.16,1,.3,1)" });
      setThumb(i);
    };
    tabs.forEach((t, i) => {
      t.addEventListener("click", () => openTab(i));
      t.addEventListener("keydown", e => { const k = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key]; if (k !== undefined) { e.preventDefault(); openTab((k + tabs.length) % tabs.length, true); } });
    });
    $$("[data-go]").forEach(b => b.addEventListener("click", () => {
      openTab(+b.dataset.go, true);
      const bar = $("[data-tabs]"); if (bar.getBoundingClientRect().top < 64) bar.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
    }));
    openTab(0); const reThumb = () => setThumb(tabs.findIndex(t => t.tabIndex === 0)); addEventListener("resize", reThumb); document.fonts && document.fonts.ready.then(reThumb);
    $$(".chk").forEach(b => b.addEventListener("click", () => pressed(b, !isOn(b))));
    const sums = (box, out, f) => { const bs = $$("button", box); bs.forEach(b => b.addEventListener("click", () => { pressed(b, !isOn(b)); out.textContent = f(bs.filter(isOn).reduce((s, x) => s + +x.dataset.amt, 0)); })); };
    sums($("#est"), $("#estSum"), usd); 
    const aBtn = $("#apprBtn"), aEnd = $("#apprEnd");
    const unsign = () => { aBtn.classList.remove("is-done"); aBtn.innerHTML = `Approve <span id="apprSum">$${$$("#appr button").filter(isOn).reduce((s, x) => s + +x.dataset.amt, 0)}</span>`; aEnd.className = ""; aEnd.innerHTML = "<b>Waiting for a signature</b><span>Press Approve on the phone</span>"; };
    $$("#appr button").forEach(b => b.addEventListener("click", () => { pressed(b, !isOn(b)); unsign(); }));
    aBtn.addEventListener("click", () => { const a = aBtn.textContent.match(/\$\d+/); if (!a || a[0] === "$0") return; aBtn.classList.add("is-done"); aBtn.textContent = "Approved and signed"; aEnd.className = "ok"; aEnd.innerHTML = `<b>Chris approved ${a[0]}</b><span>12:05 pm, signed</span>`; });
    const scan = $("#poScan"); let scanned = false;
    scan.addEventListener("click", () => {
      const box = $("#poBox"); scanned = !scanned; box.classList.remove("scan");
      const end = $("#poEnd");
      if (!scanned) { status($("#poSt"), "parts", "In transit"); end.className = ""; end.lastChild.textContent = "Not yet"; $("#poJob").textContent = "Waiting for this part"; $("#poHint").textContent = "Scan the label when it arrives."; scan.textContent = "Scan box"; scan.classList.remove("is-done"); return; }
      void box.offsetWidth; box.classList.add("scan"); scan.disabled = true;
      setTimeout(() => { scan.disabled = false; status($("#poSt"), "done", "Received"); end.className = "ok"; end.lastChild.textContent = "Today, 2:14 pm"; $("#poJob").textContent = "Ready to repair"; $("#poHint").textContent = "Alex has an alert."; scan.textContent = "Scan again"; }, still ? 0 : 950);
    });
    $$("#methods button").forEach(b => b.addEventListener("click", () => $$("#methods button").forEach(x => pressed(x, x === b))));
    const pay = $("#payBtn"); let paid = false;
    pay.addEventListener("click", () => {
      paid = !paid; $("#posts").classList.toggle("on", paid); status($("#paySt"), paid ? "done" : "ready", paid ? "Paid" : "Ready");
      $("#dueK").textContent = paid ? "Paid in full" : "Balance due"; $("#payHint").textContent = paid ? "Posted when the job closed." : "Posts to the books when you record it."; pay.textContent = paid ? "Undo" : "Record payment"; pay.classList.toggle("line", paid);
    });
    return () => {
    /* Job flow: the demo plays itself, tab after tab */
    const box = $(".panels"), me = actor(box, ""), tb = tabs.map(bar); let cleanup = [];
    const q = (s, p) => $$(s, $("#p" + p));
    const plays = [
      async w => { const ck = q(".chk", 0); ck.forEach(b => pressed(b, false)); [...q(".jh", 0), ...q(".kv>div", 0)].forEach((e, i) => an(e, rise, 250 + i * 130)); q(".shots img", 0).forEach((e, i) => an(e, { opacity: 0, transform: `translateY(2rem) rotate(${[-8, 5, 9][i]}deg) scale(.7)` }, 1100 + i * 170, 700)); ck.forEach((e, i) => an(e, rise, 1700 + i * 100)); await w(2100); me.name("Alex"); for (const b of ck) { await me.press(w, b, .5); pressed(b, true); } await w(1300); },
      async w => { const ls = q("#est button", 1), sum = $("#estSum"); sum.textContent = usd(0); an(q(".said", 1)[0], rise, 250); let t = 0, d = 850; ls.forEach((e, i) => an(e, { opacity: 0, transform: "translateX(2.5rem)" }, d + i * 420, 650)); await w(d); for (const b of ls) { const v = isOn(b) ? +b.dataset.amt : 0; if (v) tween(sum, t, t + v, 380, usd); t += v; await w(420); } await w(500); me.name("Jordan"); await me.press(w, q(".ubtn", 1)[0], .7); await w(350); },
      async w => { const ls = q("#appr button", 2); ls.forEach((b, i) => pressed(b, i < 3)); unsign(); an(q(".ph", 2)[0], { opacity: 0, transform: "translateY(5rem) rotate(-5deg)" }, 150, 900); an(q(".mini", 2)[0], { opacity: 0, transform: "translateX(4rem)" }, 400, 800); ls.forEach((e, i) => an(e, rise, 650 + i * 110)); await w(1600); me.name("Chris"); await me.press(w, ls[3], .5); ls[3].click(); await w(650); await me.press(w, ls[3], .5); ls[3].click(); await w(350); await me.press(w, aBtn, .6); aBtn.click(); an(aEnd, { opacity: 0, transform: "translateX(1.5rem)" }); await w(2100); },
      async w => { if (scanned) scan.click(); $$("#poTrack li").forEach((e, i) => an(e, { opacity: 0, transform: "translateX(-1.5rem)" }, 300 + i * 220)); an($("#poBox .bar"), { transform: "translateX(-28rem) rotate(-4deg)" }, 500, 1300, IO); await w(2000); me.name("Jordan"); await me.press(w, scan, .6); scan.click(); await w(1000); an($("#poJob"), rise); await w(2300); },
      async w => { if (paid) pay.click(); tween($("#p4 .due b"), 0, 482, 1100, usd); q("#methods button", 4).forEach((e, i) => an(e, rise, 300 + i * 110)); await w(1500); me.name("Sam"); await me.press(w, pay, .6); pay.click(); q("#posts dd", 4).forEach((e, i) => an(e, { opacity: 0, transform: "translateY(1.25rem)" }, i * 260)); await w(3200); },
    ], span = [7700, 5900, 7600, 6600, 6000];
    const tidy = () => { me.hide(); tb.forEach(b => b(0)); box.getAnimations({ subtree: true }).forEach(a => { if (!(a instanceof CSSTransition)) a.finish(); }); $("#estSum").tw = $("#p4 .due b").tw = 0; $("#estSum").textContent = usd($$("#est button").filter(isOn).reduce((s, x) => s + +x.dataset.amt, 0)); $("#p4 .due b").textContent = "$482.00"; };
    scene(box, [box, $("[data-tabs]")], async w => { for (let i = Math.max(0, tabs.findIndex(t => t.tabIndex === 0)); ; i = (i + 1) % 5) { openTab(i); tb[i](span[i]); await plays[i](w); me.hide(); tb[i](0); } }, tidy, .3);
    };
  });

  part("#problems", () => {
    /* ── Everyday problems ── */
    const qs = $$("#pq button"), cards = $$(".pcard"), track = $("#pcarT"); let pi = 0;
    const openQ = i => {
      pi = (i + qs.length) % qs.length;
      qs.forEach((b, n) => { b.setAttribute("aria-expanded", n === pi); $("#" + b.getAttribute("aria-controls")).hidden = n !== pi; });
      cards.forEach((c, n) => { c.classList.toggle("on", n === pi); c.setAttribute("aria-hidden", n !== pi); });
      track.style.transform = `translateX(${-(cards[pi].offsetLeft - cards[0].offsetLeft)}px)`;
    };
    qs.forEach((b, i) => b.addEventListener("click", () => openQ(i)));
    cards.forEach((c, i) => c.addEventListener("click", () => i !== pi && openQ(i)));
    $("#pPrev").addEventListener("click", () => openQ(pi - 1)); $("#pNext").addEventListener("click", () => openQ(pi + 1));
    const steady = () => { const box = $("#pq"), keep = pi; box.style.minHeight = ""; let h = 0; qs.forEach((b, i) => { openQ(i); h = Math.max(h, [...box.children].reduce((s, e) => s + e.offsetHeight + 10, -10)); }); box.style.minHeight = h + "px"; openQ(keep); };
    steady(); document.fonts && document.fonts.ready.then(steady);
    let st, sw = innerWidth; addEventListener("resize", () => { if (innerWidth === sw) return; sw = innerWidth; clearTimeout(st); st = setTimeout(steady, 150); });
    return () => {
    /* Everyday problems: each one gets solved in front of you */
    const pb = qs.map(b => bar(b.closest(".pq-i"))), t1 = $(".lr li", cards[0]), st1 = $(".st", t1), tk = $(".tick", t1), q1 = $$(".qty", cards[1])[2], sp = $(".spent b"), pa = actor($("#pcar"), "");
    const check = on => { tk.classList.toggle("on", on); tk.innerHTML = on ? `<svg aria-hidden="true"><use href="#check"/></svg>` : ""; status(st1, on ? "done" : "late", on ? "Done" : "Overdue"); };
    const solve = [
      async w => { check(false); await w(900); pa.name("Alex"); await pa.press(w, tk, .6); check(true); await w(2600); },
      async w => { q1.textContent = 9; await w(1900); q1.textContent = 8; q1.animate([{ transform: "translateY(-.8rem)", opacity: 0 }, {}], { duration: 400, easing: OUT }); await w(2700); },
      async w => { $$("figure", cards[2]).forEach((e, i) => an(e, { opacity: 0, transform: `translateY(2rem) rotate(${[-6, 5, 4, -5][i]}deg) scale(.8)` }, 250 + i * 380, 700)); await w(4800); },
      async w => { tween(sp, 0, 284, 1500, usd); await w(4600); },
    ], need = [4700, 4700, 4900, 4700];
    scene($("#pcar"), [$("#pq"), $("#pcar")], async w => { for (let i = pi; ; i = (i + 1) % 4) { openQ(i); $$(".lr li", cards[i]).forEach((e, n) => an(e, { opacity: 0, transform: "translateX(2rem)" }, 150 + n * 110)); pb[i](need[i]); await solve[i](w); pa.hide(); pb[i](0); } }, () => { pa.hide(); pb.forEach(b => b(0)); q1.textContent = 8; sp.tw = 0; sp.textContent = "$284.00"; }, .3);
    };
  });

  part("#clock", () => {
    /* ── Time clock ── */
    const pad = n => String(n).padStart(2, "0");
    let shift = 2 * 3600 + 14 * 60 + 2, jt = 38 * 60 + 1, inS = true, inJ = true;
    const paint = () => { $("#ckT").textContent = `${Math.floor(shift / 3600)}:${pad(Math.floor(shift / 60) % 60)}:${pad(shift % 60)}`; $("#jtT").textContent = `${pad(Math.floor(jt / 60))}:${pad(jt % 60)}`; };
    const state = () => { $("#ckBtn").textContent = inS ? "Clock out" : "Clock in"; $("#ckNote").textContent = inS ? "Clocked in at 8:28 am" : "Clocked out"; $("#jtBtn").textContent = inJ ? "Pause" : "Resume"; $("#jtS").textContent = inJ ? "Running" : "Paused"; };
    setInterval(() => { if (document.hidden) return; if (inS) shift++; if (inJ) jt++; if (inS || inJ) paint(); }, 1000);
    $("#ckBtn").addEventListener("click", () => { inS = !inS; if (!inS) inJ = false; state(); });
    $("#jtBtn").addEventListener("click", () => { inJ = !inJ; if (inJ) inS = true; state(); });
  });

  part("#plans", () => {
    /* ── Pricing ── */
    $$("#bill button").forEach(b => b.addEventListener("click", () => {
      const y = b.dataset.y === "1", f = n => { const v = y ? n * 10 / 12 : n; return "$" + (Number.isInteger(v) ? v : v.toFixed(2)); };
      $$("#bill button").forEach(x => pressed(x, x === b));
      $$("#plans article").forEach((a, i) => { if (moving) $(".price b", a).animate([{ transform: `translateY(${y ? "" : "-"}1.25rem)`, opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 500, delay: i * 70, easing: "cubic-bezier(.16,1,.3,1)", fill: "backwards" }); const m = +a.dataset.m; $(".price b", a).textContent = f(m); $(".bn", a).textContent = y ? `Billed $${(m * 10).toLocaleString("en-US")} a year, you save $${m * 2}` : "Month to month, no contract"; });
      $$("#plans [data-x]").forEach(x => { x.textContent = f(+x.dataset.x); });
    }));
  });

  part("#checkin", () => {
    const c = $("#checkin"); onceEls.push(c); seenOnce(c);
  });

  part("#schedule", () => {
    const c = $("#schedule"); onceEls.push(c); seenOnce(c);
    return () => {
    /* Scheduler: a new job is dropped into the free slot */
    const cal = $(".cal"), nj = $$(".ev", cal).pop(), sam = $$(".cal-h>div", cal).pop(), ca = actor(cal, ""), samT = $("em", sam), samL = $(".load i", sam);
    const load = on => { samT.textContent = on ? "4h 30m of 8h" : "3h of 8h"; samL.style.setProperty("--l", on ? .5625 : .375); };
    let drag = null;
    scene(cal, [], async w => { for (;;) {
      nj.classList.add("off"); load(false); await w(2400); ca.name("Jordan");
      nj.classList.remove("off"); nj.classList.add("held"); const far = -Math.min(cal.clientWidth * .55, 420);
      drag = nj.animate([{ transform: `translate(${far}px,-7rem) rotate(-5deg) scale(1.04)`, opacity: 0 }, { transform: `translate(${far}px,-7rem) rotate(-5deg) scale(1.04)`, opacity: 1, offset: .2 }, { transform: "translate(0,0) rotate(-3deg) scale(1.04)", opacity: 1, offset: .88 }, { transform: "none", opacity: 1 }], { duration: 2200, easing: IO });
      const c = $(".cur", cal), a = cal.getBoundingClientRect(), r = nj.parentElement.getBoundingClientRect(), x = r.left - a.left + r.width * .6, y = r.top - a.top + nj.offsetTop + 26;
      c.classList.remove("move"); c.style.opacity = 1; c.animate([{ transform: `translate(${x + far}px,${y - 112}px)`, opacity: 0 }, { transform: `translate(${x + far}px,${y - 112}px)`, opacity: 1, offset: .2 }, { transform: `translate(${x}px,${y}px)`, opacity: 1, offset: .88 }, { transform: `translate(${x}px,${y}px)`, opacity: 1 }], { duration: 2200, easing: IO, fill: "forwards" });
      await w(2200); nj.classList.remove("held"); load(true); await w(900); c.getAnimations().forEach(z => z.cancel()); ca.hide(); await w(2800);
    } }, () => { nj.classList.remove("off", "held"); if (drag) drag.cancel(); $(".cur", cal).getAnimations().forEach(z => z.cancel()); ca.hide(); load(true); }, .45);
    };
  });

  part("#tracker", () => {
    const c = $("#tracker"); onceEls.push(c); seenOnce(c);
    return () => {
    /* Closing: the customer watches the job move */
    const tr = $("#tracker"), item = tr.dataset.item, th = $(".tr-h", tr), li = $$(".tl li", tr), say4 = ["checked in.", "approved.", "being repaired.", "ready for pickup."];
    const at = n => { li.forEach((e, i) => { e.className = i < n ? "ok" : i === n ? "now" : "todo"; }); th.textContent = `Your ${item} is ${say4[n]}`; th.animate([{ opacity: 0, transform: "translateY(.75rem)" }, {}], { duration: 450, easing: OUT }); li[n].animate([{ transform: "translateX(-.5rem)", opacity: .3 }, {}], { duration: 450, easing: OUT }); };
    const done = () => { li.forEach((e, i) => { e.className = i < 3 ? "ok" : "now"; }); th.textContent = `Your ${item} is ready for pickup.`; };
    scene(tr, [], async w => { await w(700); for (;;) { for (let n = 0; n < 4; n++) { at(n); await w(1500); } await w(3200); } }, done, .4);
    };
  });

  part(".icons", () => {

    return () => {
    /* Small loops: tour icons take turns, the round photos change */
    const ic = $$(".icons svg");
    scene($(".icons"), [], async w => { await w(1200); for (let i = 0; ; i = (i + 1) % ic.length) { ic[i].animate([{ transform: "none" }, { transform: "translateY(-.375rem) scale(1.18) rotate(-7deg)", offset: .35 }, { transform: "none" }], { duration: 900, easing: IO }); await w(650); } }, () => {}, .2);
    };
  });

  part(".faces", () => {
    const c = $(".faces"); onceEls.push(c); seenOnce(c);
    return () => {
    const fs = $$(".faces img"), pool = ["repair-lab-2-600", "washer-600", "watch-bench-1280", "mechanic-stool-600", "gem-setting-1280", "generator-red-600"].map(photo), base = fs.map(i => i.src);
    scene($("#indTitle"), [], async w => { await w(2000); for (let n = 0; ; n++) { const f = fs[n % 3], a = f.animate([{}, { transform: "scale(0)" }], { duration: 260, easing: IO, fill: "forwards" }); await w(270); f.src = pool[(n * 2 + 1) % pool.length]; f.style.objectPosition = "50% 50%"; a.cancel(); f.animate([{ transform: "scale(0)" }, {}], { duration: 420, easing: OUT }); await w(900); } }, () => fs.forEach((f, i) => { f.src = base[i]; f.style.objectPosition = ""; }), .5);
    };
  });

  part("#pieces", () => {
    /* ── Pieces come together, tied to the scroll ── */
    const asm = $("#pieces"), sheet = $("#sheet"), head = $("#asmHead"), bg = $(".sheet-bg"), pcs = $$(".pc");
    const big = matchMedia("(min-width:1000px) and (min-height:640px)");
    const initPieces = () => {
      let m = [], hy = 0, hs = 1, p = -1, goal = 0, raf = 0;
      const clamp = n => Math.min(1, Math.max(0, n)), ease = t => t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
      const measure = () => {
        asm.classList.toggle("live", big.matches);
        [...pcs, head, bg].forEach(e => { e.style.transform = ""; e.style.opacity = ""; });
        const pin = $(".asm-pin").getBoundingClientRect();
        m = pcs.map((e, i) => {
          const r = e.getBoundingClientRect();
          if (!big.matches) return { dx: (i % 2 ? 1 : -1) * 48, dy: 24, r: (i % 2 ? 2.500 : -2.500), s: 1 };
          return { dx: pin.width * e.dataset.x - (r.left - pin.left + r.width / 2), dy: pin.height * e.dataset.y - (r.top - pin.top + r.height / 2), r: +e.dataset.r, s: i ? .82 : .62 };
        });
        const h = head.getBoundingClientRect(), t = $("#asmTitle"), rng = document.createRange(); rng.selectNodeContents(t);
        hs = big.matches ? Math.min(pin.width * .6 / rng.getBoundingClientRect().width, 1.9) : 1;
        hy = big.matches ? pin.height * .5 - (h.top - pin.top + h.height / 2) : 0; p = -1; read(); p = goal; draw();
      };
      const read = () => { const r = asm.getBoundingClientRect(), vh = innerHeight; goal = big.matches ? clamp((64 - r.top) / (r.height - vh + 64)) : clamp((vh * .98 - sheet.getBoundingClientRect().top) / (vh * .6)); if (!raf) raf = requestAnimationFrame(tick); };
      const draw = () => {
        pcs.forEach((e, i) => { const t = clamp((p - .16 - i * .03) / .5), k = 1 - ease(big.matches ? t : p), ky = big.matches ? 1 - ease(clamp(t * 1.5)) : k, a = m[i], f = moving ? performance.now() / 1000 + i * 1.7 : 0, sway = Math.sin(f * 1.1) * 12, tilt = Math.sin(f * .8) * 1.6; e.style.transform = k ? `translate(${a.dx * k}px,${(a.dy + sway) * ky}px) rotate(${(a.r + tilt) * k}deg) scale(${1 - (1 - a.s) * k})` : ""; });
        const whole = p > (big.matches ? .8 : .97); if (whole !== sheet.classList.contains("whole")) sheet.classList.toggle("whole", whole);
        if (big.matches) { const h = 1 - ease(clamp((p - .02) / .28)); head.style.transform = `translateY(${hy * h}px) scale(${1 + (hs - 1) * h})`; bg.style.opacity = clamp((p - .5) / .2); bg.style.transform = `scale(${.96 + .04 * clamp((p - .5) / .2)})`; }
      };
      const tick = () => { raf = 0; const d = goal - p; p = Math.abs(d) < .0005 ? goal : p + d * .16; draw(); if (p !== goal || (near && moving && p < .9)) raf = requestAnimationFrame(tick); };
      let near = false; new IntersectionObserver(es => { near = es[es.length - 1].isIntersecting; if (near) read(); }).observe(asm); mbHook = read;
      addEventListener("scroll", read, { passive: true });
      let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(measure, 120); });
      measure(); if (document.fonts) document.fonts.ready.then(measure);
      addEventListener("load", measure);
    };
    return () => {
    initPieces();
    };
  });

  /* ── The strip of trades slides by; it stops under the pointer or focus ── */
  part(".strip", () => {
    const t = $(".strip-t"), c = t.cloneNode(true); c.setAttribute("aria-hidden", "true"); $$("a", c).forEach(a => { a.tabIndex = -1; });
    return () => { t.after(c); $(".strip").classList.add("go"); };
  });

  /* ── One job, seen from both sides of the counter ── */
  part("#both", sec => {
    const btns = $$(".bs button", sec), screens = $$(".cs", sec), log = $$(".blog li", sec), st = $("#bothSt"); let now = 0;
    const S = [["new", "New"], ["diag", "Estimate sent"], ["repair", "In repair"], ["ready", "Ready"], ["done", "Paid"]];
    const open = i => {
      now = i; btns.forEach((b, n) => { b.setAttribute("aria-pressed", n === i); });
      screens.forEach((s, n) => { s.hidden = n !== i; s.classList.toggle("play", n === i); }); log.forEach((l, n) => { l.className = n < i ? "ok" : n === i ? "ok now" : ""; }); status(st, ...S[i]);
      if (moving) log[i].animate([{ transform: "translateX(-1rem)", opacity: 0 }, {}], { duration: 500, delay: 250, easing: "cubic-bezier(.16,1,.3,1)", fill: "backwards" });
    };
    btns.forEach((b, i) => b.addEventListener("click", () => open(i))); open(0);
    return () => {
      const bars = btns.map(bar), ph = $(".bothp", sec), me = actor(ph, "Chris");
      scene($(".both", sec), [$(".both", sec)], async w => { for (let i = now; ; i = (i + 1) % 5) {
        open(i); bars[i](i === 1 ? 5200 : 3600);
        if (i === 1) { const ls = $$(".cs-l li", screens[1]), b = $(".cs-b", screens[1]); ls.forEach(l => l.classList.remove("on")); b.textContent = "Approve"; await w(900); for (const l of ls) { await me.press(w, l, .2); l.classList.add("on"); } await me.press(w, b, .6); b.textContent = "Approved and signed"; await w(700); me.hide(); } else await w(3600);
        bars[i](0);
      } }, () => { me.hide(); bars.forEach(b => b(0)); $$(".cs-l li", sec).forEach(l => l.classList.add("on")); }, .35);
    };
  });

  /* ── Switching: files fly in and become records ── */
  part(".movein", box => () => {
    const files = $$(".mv-f", box), rows = $$(".mv-r", box), dest = $(".mv-to", box), pct = $(".mv-p i", box);
    const n = rows.map(r => +$("b", r).dataset.n), fmt = v => Math.round(v).toLocaleString("en-US");
    const rest = () => { files.forEach(f => f.getAnimations().forEach(a => a.cancel())); rows.forEach((r, i) => { const b = $("b", r); b.tw = 0; b.textContent = fmt(n[i]); r.classList.add("on"); }); pct.style.transform = ""; };
    scene(box, [], async w => { for (;;) {
      rest(); rows.forEach(r => { $("b", r).textContent = "0"; r.classList.remove("on"); }); pct.style.transform = "scaleX(0)";
      files.forEach((f, i) => an(f, { opacity: 0, transform: `translateY(2rem) rotate(${[-9, 6, -4][i]}deg)` }, i * 130)); await w(1400);
      for (let i = 0; i < files.length; i++) {
        const a = files[i].getBoundingClientRect(), b = rows[i].getBoundingClientRect(), x = b.left + b.width * .3 - a.left - a.width / 2, y = b.top + b.height / 2 - a.top - a.height / 2;
        files[i].animate([{ transform: "none", opacity: 1 }, { transform: `translate(${x * .5}px,${y * .5 - 46}px) rotate(7deg) scale(.86)`, opacity: 1, offset: .5 }, { transform: `translate(${x}px,${y}px) scale(.25)`, opacity: 0 }], { duration: 950, easing: IO, fill: "forwards" });
        await w(820); rows[i].classList.add("on"); tween($("b", rows[i]), 0, n[i], 1100, fmt); pct.style.transform = `scaleX(${(i + 1) / files.length})`; dest.animate([{}, { transform: "scale(1.012)" }, {}], { duration: 320 }); await w(520);
      }
      await w(4200);
    } }, rest, .4);
  });

  /* ── Trade pages: the check-in form fills itself, the job changes status ── */
  part(".intake", form => () => {
    const v = $$("dd", form), full = v.map(e => e.textContent);
    const rest = () => v.forEach((e, i) => { e.textContent = full[i]; e.parentElement.classList.remove("at"); });
    scene(form, [], async w => { for (;;) {
      v.forEach(e => { e.textContent = "\u00a0"; }); await w(500);
      for (let i = 0; i < v.length; i++) { const r = v[i].parentElement; r.classList.add("at"); for (let c = 1; c <= full[i].length; c++) { v[i].textContent = full[i].slice(0, c); await w(26); } await w(170); r.classList.remove("at"); }
      await w(5200);
    } }, rest, .4);
  });
  part(".th-job", card => {
    const st = $(".st", card), note = $("em", card), S = [["new", "New", "Checked in"], ["diag", "Estimate", "Waiting for a yes"], ["done", "Approved", "Signed on a phone"], ["repair", "In repair", "On the bench"], ["ready", "Ready", "Ready for pickup"]], who = note.dataset.id;
    return () => scene(card, [], async w => { await w(1500); for (let i = 0; ; i = (i + 1) % S.length) { status(st, S[i][0], S[i][1]); note.textContent = who + ", " + S[i][2].toLowerCase(); await w(1900); } }, () => { status(st, "ready", "Ready"); note.textContent = who + ", ready for pickup"; }, .6);
  });
  part(".five", el => { onceEls.push(el); seenOnce(el, .4); });

  /* ── AI draft: the complaint is typed, the lines appear ── */
  part(".draft", box => () => {
    const q = $("q", box), full = q.textContent, ls = $$("li", box), sum = $(".dr-t b", box);
    const rest = () => { q.textContent = full; ls.forEach(l => { l.style.opacity = ""; }); sum.tw = 0; sum.textContent = "$429.00"; };
    scene(box, [], async w => { for (;;) {
      q.textContent = ""; ls.forEach(l => { l.style.opacity = 0; }); sum.textContent = "$0.00"; await w(500);
      for (let c = 1; c <= full.length; c++) { q.textContent = full.slice(0, c); await w(34); }
      await w(500); let t = 0; for (const l of ls) { l.style.opacity = ""; an(l, { opacity: 0, transform: "translateX(2rem)" }); const v = +l.dataset.v; tween(sum, t, t + v, 420, usd); t += v; await w(560); }
      await w(4800);
    } }, rest, .4);
  });

  /* ── Pricing calculator ── */
  part("#calc", box => {
    const N = { p: 4, l: 1 }, cap = { p: 60, l: 20 }, sum = $("#cSum"); let x = 1;
    const many = (n, one, all) => n + " " + (n === 1 ? one : all), usd = v => "$" + Math.round(v).toLocaleString("en-US");
    const plan = (name, base, seats, place) => {
      const np = Math.max(0, N.p - seats), nl = N.l - 1, rows = [[`${name}, with ${seats} people and 1 location`, base]];
      if (np) rows.push([many(np, "extra person", "extra people") + ", $" + 6 * x + " each", 6 * np]);
      if (nl) rows.push([many(nl, "extra location", "extra locations") + ", $" + place * x + " each", place * nl]);
      return { name, rows, all: rows.reduce((t, r) => t + r[1], 0) * x };
    };
    const paint = () => {
      const { p, l } = N, per = x === 1 ? "a month" : "a year", shop = plan("Shop", 69, 4, 49), solo = p <= 2 && l === 1, fit = solo ? plan("Solo", 29, 2, 0) : shop, up = solo ? shop : plan("Pro", 129, 8, 79);
      $("#cP").textContent = p; $("#cL").textContent = l; $("#cPn").textContent = p === 1 ? "person" : "people"; $("#cLn").textContent = l === 1 ? "location" : "locations";
      $$("[data-step]", box).forEach(b => { const [k, d] = [b.dataset.step[0], +b.dataset.step.slice(1)]; b.disabled = N[k] + d < 1 || N[k] + d > cap[k]; });
      $("#cFit").textContent = fit.name; $("#cPer").textContent = per; $("#cLines").innerHTML = fit.rows.map(([a, v]) => `<li><span>${a}</span><b>${usd(v * x)}</b></li>`).join("");
      $("#cUp").textContent = `Need ${solo ? "stock, reports or unlimited jobs" : "payroll, purchase orders or stock transfers"}? ${up.name} is ${usd(up.all)} ${per}.`;
      const was = +sum.dataset.v || 0; sum.dataset.v = fit.all; sum.tw = 0; if (moving && was && typeof tween === "function") tween(sum, was, fit.all, 450, usd); else sum.textContent = usd(fit.all);
    };
    $$("[data-step]", box).forEach(b => b.addEventListener("click", () => { N[b.dataset.step[0]] += +b.dataset.step.slice(1); paint(); }));
    const ys = $$("[data-cy]", box); ys.forEach(b => b.addEventListener("click", () => { x = b.dataset.cy === "1" ? 10 : 1; ys.forEach(o => pressed(o, o === b)); paint(); })); paint();
  });

  /* ── Free tools. Nothing typed here is sent or stored ── */
  part("#tkForm", form => {
    const put = (k, v) => $$(`[data-tko="${k}"]`).forEach(o => { o.textContent = v; });
    const day = v => v ? new Date(v + "T12:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";
    const label = () => { $("#tkIdIn").textContent = $("#tkIdLab").textContent = $("#tkTrade").value; };
    const all = () => { $$("[data-tk]", form).forEach(i => put(i.dataset.tk, i.type === "date" ? day(i.value) : i.value)); label(); };
    form.addEventListener("input", all); form.addEventListener("reset", () => setTimeout(all)); form.addEventListener("submit", e => e.preventDefault());
    $("#tkPrint").addEventListener("click", () => print()); all();
  });
  part("#pricer", () => {
    const n = k => Math.max(0, parseFloat($("#pr" + k).value) || 0), set = (k, v) => { $("#pr" + k).textContent = v; };
    const money = v => (v < 0 ? "-" : "") + $("#prCur").value + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const sum = () => {
      const h = n("Min") / 60, part = n("Part") * (1 + n("Mark") / 100), labor = h * n("Rate"), price = part + labor, cost = n("Part") + h * n("Cost"), keep = price - cost;
      set("Price", money(price)); set("P", money(part)); set("L", money(labor)); set("C", money(cost)); set("K", money(keep)); set("M", price ? Math.round(keep / price * 100) + "%" : "0%");
      const hours = n("Hours") * Math.min(100, n("Bill")) / 100, hour = hours ? (n("Rent") + n("Wage")) / hours : 0;
      set("B", Math.round(hours * 10) / 10 + ""); set("H", hours ? money(hour) : "Add your hours"); set("T", hours ? money(hour / .7) : "Add your hours");
    };
    $$(".pr form").forEach(f => { f.addEventListener("input", sum); f.addEventListener("submit", e => e.preventDefault()); }); sum();
  });

  /* ── Reports: two real screens, one switch ── */
  part("#repPick", pick => {
    const btns = $$("button", pick), figs = $$(".rep-s"); let on = 0;
    const open = i => { on = i; btns.forEach((b, n) => pressed(b, n === i)); figs.forEach((f, n) => { f.hidden = n !== i; }); figs.forEach((f, n) => f.classList.toggle("play", n === i)); if (moving) figs[i].animate([{ opacity: 0, transform: "translateX(3rem)" }, {}], { duration: 700, easing: "cubic-bezier(.16,1,.3,1)" }); };
    btns.forEach((b, i) => b.addEventListener("click", () => open(i)));
    return () => { const bars = btns.map(bar); scene($(".reps"), [pick, $(".reps")], async w => { for (;;) { bars[on](5200); await w(5200); bars[on](0); open(1 - on); } }, () => bars.forEach(b => b(0)), .35); };
  });

  /* ── The counter: a till that adds up ── */
  part("#pos", box => {
    const D = JSON.parse($("#tills").textContent), usd = v => "$" + v.toLocaleString("en-US"), START = [0, 3, 5], picks = $$("#poPick button");
    const ic = id => `<svg aria-hidden="true"><use href="#${id}"/></svg>`, sum = $("#poSum"), lines = $("#poLines"), find = $("#poFind"), go = $("#poGo");
    let k = box.dataset.k, items = D.sets[k], cart = new Map(), way = "Cash", got = 0, was = 0;
    const mini = $("#poMini"), miniOk = $(".pm-ok"), still2 = h => h.replace(/<button[^>]*>/g, "<i>").replace(/<\/button>/g, "</i>");
    const total = () => [...cart].reduce((t, [i, q]) => t + items[i].p * q, 0);
    const pay = () => {
      const t = total(), b = Math.floor(t / 50) * 50 + 50, c = b % 100 ? b + 50 : b + 100; if (got < t || ![t, b, c].includes(got)) got = t;
      $$("[data-pay]", box).forEach(x => pressed(x, x.dataset.pay === way));
      const cash = way === "Cash"; $("#poCash").hidden = !cash; $("#poMachine").hidden = cash; $("#poMachine").textContent = way === "Card" ? "Take it on your card machine, then press Charge." : "Recorded in your bank account.";
      $$("#poCash button").forEach((x, n) => { const v = [t, b, c][n]; x.dataset.cash = v; x.textContent = usd(v); x.disabled = !t; pressed(x, !!t && v === got); });
      $("#poChange").textContent = usd(cash ? got - t : 0); go.textContent = t ? `Charge ${usd(t)}` : "Charge"; go.disabled = !t;
      $$(".po-w span", mini).forEach(x => x.classList.toggle("on", x.textContent === way)); $(".pm-t", mini).textContent = usd(t); $(".po-go", mini).textContent = go.textContent;
      sum.tw = 0; if (moving && was !== t) tween(sum, was, t, 420, v => usd(Math.round(v))); else sum.textContent = usd(t); was = t;
    };
    const paint = fresh => {
      const n = [...cart.values()].reduce((a, b) => a + b, 0); $("#poCount").textContent = n ? n + (n === 1 ? " item" : " items") : "";
      $$(".po-t", box).forEach(b => { const q = cart.get(+b.dataset.i) || 0; b.classList.toggle("on", q > 0); $("u", b).textContent = q || ""; });
      lines.innerHTML = [...cart].map(([i, q]) => { const x = items[i]; return `<li><i class="po-i t${x.t}">${x.i}</i><div><p>${x.n}</p><span class="po-q"><button type="button" data-q="${i},-1" aria-label="One less, ${x.n}">${ic("minus")}</button><b>${q}</b><button type="button" data-q="${i},1" aria-label="One more, ${x.n}">${ic("plus")}</button></span></div><b>${usd(x.p * q)}</b></li>`; }).join("") || '<li class="po-e">Tap an item to start a sale.</li>';
      $(".po-ls", mini).innerHTML = still2(lines.innerHTML); $(".pm-n", mini).textContent = $("#poCount").textContent; const ml = $(".po-ls", mini); ml.scrollTop = 1e4; if (fresh && moving) ml.lastElementChild.animate([{ opacity: 0, transform: "translateX(-1rem)" }, {}], { duration: 450, delay: 500, easing: OUT, fill: "backwards" });
      if (fresh && moving) { const l = lines.lastElementChild; lines.scrollTop = 1e4; l.animate([{ opacity: 0, transform: "translateX(-1.5rem)" }, {}], { duration: 450, easing: OUT }); }
      pay();
    };
    const shown = done => { $("#poOpen").hidden = done; $("#poDone").hidden = !done; $("#poClear").hidden = done; mini.style.visibility = done ? "hidden" : ""; miniOk.hidden = !done; if (done) { $(".po-pd", miniOk).textContent = $("#poPaid").textContent; if (moving) $(".po-ok", miniOk).animate([{ transform: "scale(.3)", opacity: 0 }, {}], { duration: 600, easing: OUT }); } };
    /* The item leaves the shelf and lands on its line in the sale */
    const fly = i => {
      const from = $(`.po-t[data-i="${i}"] .po-i`, box), q = $(`[data-q="${i},1"]`, lines), to = q && $(".po-i", q.closest("li")); if (!moving || !to || box.clientWidth < 800) return;
      const o = box.getBoundingClientRect(), a = from.getBoundingClientRect(), b = to.getBoundingClientRect(), c = from.cloneNode(true); c.classList.add("po-fly"); c.setAttribute("aria-hidden", "true");
      c.style.cssText = `left:${a.left - o.left}px;top:${a.top - o.top}px;width:${a.width}px;height:${a.height}px`; box.append(c);
      const x = b.left + b.width / 2 - a.left - a.width / 2, y = b.top + b.height / 2 - a.top - a.height / 2, z = b.height / a.height, at = (m, r) => `translate(${x * m}px,${y * m - r}px)`;
      c.animate([{ transform: "none" }, { transform: at(.45, 46) + ` scale(${(1 + z) / 2}) rotate(4deg)`, offset: .5 }, { transform: at(1, 0) + ` scale(${z})`, opacity: 1, offset: .92 }, { transform: at(1, 0) + ` scale(${z})`, opacity: 0 }], { duration: 720, easing: IO }).onfinish = () => c.remove();
      to.animate([{ opacity: 0 }, { opacity: 0, offset: .9 }, {}], { duration: 720 });
    };
    const add = i => { shown(false); const fresh = !cart.has(i); cart.set(i, (cart.get(i) || 0) + 1); paint(fresh); fly(i); if (moving) $(`.po-t[data-i="${i}"] u`, box).animate([{ transform: "scale(0)" }, { transform: "scale(1.25)", offset: .6 }, {}], { duration: 380, easing: OUT }); };
    const charge = () => {
      const t = total(), ch = way === "Cash" ? got - t : 0; if (!t) return;
      $("#poPaid").textContent = `${usd(t)} paid`; $("#poHow").textContent = way === "Cash" ? (ch ? `${usd(got)} in cash. Give back ${usd(ch)}.` : "Exact cash. No change to give.") : way === "Card" ? "By card, on your own machine." : "By bank transfer."; $("#poSent").textContent = "";
      const row = (a, v, c = "") => `<p${c}><span>${a}</span><b>${usd(v)}</b></p>`, all = [...cart], more = all.slice(3).reduce((s, [i, q]) => s + items[i].p * q, 0);
      $("#poSlip").innerHTML = all.slice(0, 3).map(([i, q]) => row((q > 1 ? q + " x " : "") + items[i].n, items[i].p * q)).join("") + (more ? row(`${all.length - 3} more`, more) : "") + row("Total", t, ' class="t"') + (ch ? row("Change", ch) : ""); shown(true);
      if (moving) $("#poSlip").animate([{ transform: "translateY(-101%)" }, { transform: "translateY(-62%)", offset: .3 }, { transform: "translateY(-60%)", offset: .42 }, { transform: "translateY(-22%)", offset: .74 }, { transform: "translateY(-20%)", offset: .84 }, {}], { duration: 1300, delay: 250, fill: "backwards" });
      if (moving) [...$("#poDone").children].forEach((c, n) => c.animate([{ opacity: 0, transform: n ? "translateY(.75rem)" : "scale(.4)" }, {}], { duration: 500, delay: n * 70, easing: OUT, fill: "backwards" }));
    };
    const send = t => { $("#poSent").textContent = t; if (moving) { $(".po-slip", box).animate([{}, { transform: "translateY(-.625rem) scale(1.02)" }, {}], { duration: 520, easing: OUT }); $("#poSent").animate([rise, {}], { duration: 450, easing: OUT }); } };
    const reset = (on = START) => { cart = new Map(on.map(i => [i, 1])); way = "Cash"; got = 0; shown(false); paint(); };
    const shop = n => {
      k = n; items = D.sets[n]; find.value = ""; filter(); $("#poTag").textContent = "Sample " + D.shops[n]; $("#poName").textContent = D.names[n]; picks.forEach(b => pressed(b, b.dataset.till === n));
      $$(".po-t", box).forEach((b, i) => { const x = items[i], ico = $("i", b); ico.className = "po-i t" + x.t; ico.innerHTML = x.i; $("b", b).textContent = x.n; $("strong", b).textContent = usd(x.p); $("em", b).textContent = x.s; if (moving) b.animate([{ opacity: 0, transform: "translateY(.75rem)" }, {}], { duration: 450, delay: i * 35, easing: OUT, fill: "backwards" }); });
      reset();
    };
    const filter = () => { const s = find.value.trim().toLowerCase(); let n = 0; $$(".po-g li", box).forEach((l, i) => { l.hidden = !!s && !items[i].n.toLowerCase().includes(s); n += !l.hidden; }); $("#poNone").hidden = n > 0; };
    find.addEventListener("input", filter);
    box.addEventListener("click", ev => {
      const b = ev.target.closest("button"); if (!b) return; const d = b.dataset;
      if (d.i) add(+d.i);
      else if (d.q) { const [i, v] = d.q.split(",").map(Number), q = cart.get(i) + v; if (q) cart.set(i, q); else cart.delete(i); paint(); ($(`[data-q="${i},${v}"]`, lines) || $("button", lines) || find).focus({ preventScroll: true }); }
      else if (d.pay) { way = d.pay; pay(); } else if (d.cash) { got = +d.cash; pay(); }
      else if (d.rc) send(d.rc);
      else if (b === go) { charge(); $("#poNext").focus({ preventScroll: true }); } else if (b.id === "poNext" || b.id === "poClear") { reset([]); find.focus({ preventScroll: true }); }
    });
    tillHook = shop; if (tillTrade && tillTrade !== k) shop(tillTrade); else reset();
    let s; picks.forEach(b => b.addEventListener("click", () => { shop(b.dataset.till); if (s) { s.stop(); s.go(); } }));
    return () => {
      const me = actor(box, "Sam"), tile = i => $(`.po-t[data-i="${i}"]`, box); me.name("Sam");
      s = scene(box, [box], async w => { for (;;) {
        reset([START[0], START[1]]); await w(900); await me.press(w, tile(START[2]), .5); add(START[2]); await w(700);
        await me.press(w, $$("#poCash button")[1], .5); got = +$$("#poCash button")[1].dataset.cash; pay(); await w(700);
        await me.press(w, go, .55); charge(); await w(1900); const wa = $$(".po-x button", box)[2]; await me.press(w, wa, .5); send(wa.dataset.rc); await w(700); me.hide(); await w(2000);
        if (picks.length) { const ks = picks.map(b => b.dataset.till); shop(ks[(ks.indexOf(k) + 1) % ks.length]); await w(500); }
      } }, () => { me.hide(); $$(".po-fly", box).forEach(f => f.remove()); if (!s || !s.held) reset(); }, .45);
    };
  });

  /* ── Menu panel ── */
  part(".sub-b", b => {
    const p = $("#indMenu"), li = b.parentElement, desk = matchMedia("(min-width:1000px)"); let t;
    const set = on => { clearTimeout(t); b.setAttribute("aria-expanded", on); p.classList.toggle("on", on); };
    b.addEventListener("click", e => set(e.detail && desk.matches && li.matches(":hover") && p.classList.contains("on") && li.dataset.h ? true : b.getAttribute("aria-expanded") !== "true"));
    li.addEventListener("pointerenter", e => { if (e.pointerType === "mouse" && desk.matches) { li.dataset.h = 1; set(true); } });
    li.addEventListener("pointerleave", e => { if (e.pointerType === "mouse" && desk.matches) { clearTimeout(t); t = setTimeout(() => { delete li.dataset.h; set(false); }, 160); } });
    addEventListener("keydown", e => { if (e.key === "Escape" && p.classList.contains("on")) { set(false); b.focus(); } });
    document.addEventListener("pointerdown", e => { if (!li.contains(e.target)) set(false); });
    li.addEventListener("focusout", e => { if (e.relatedTarget && !li.contains(e.relatedTarget)) set(false); });
  });

  const startMotion = () => {
    document.documentElement.classList.add("mo", "opening"); setTimeout(() => document.documentElement.classList.remove("opening"), 2600);

    /* Headlines rise word by word, blocks follow */
    const words = el => { [...el.childNodes].forEach(n => { if (n.nodeType !== 3 || !n.data.trim()) return; const f = document.createDocumentFragment(); n.data.split(/([ \n]+)/).forEach(t => { if (!t) return; if (/^[ \n]+$/.test(t)) return f.append(" "); const s = document.createElement("span"); s.className = "wd"; s.textContent = t; f.append(s); }); n.replaceWith(f); }); $$(".wd", el).forEach((s, i) => s.style.setProperty("--i", i)); };
    $$(".title,#indTitle,#startTitle").forEach(t => { words(t); t.classList.add("rw"); });
    const groups = [".head .lede", "#industries>.wrap>.lede", ".pills", ".panels", ".bill", ".app-copy>*", ".pq-i", ".pcar", ".slab", ".icons li", ".trades li", ".plans article", ".proms li", ".end .lede", ".end .ctas", "#tracker", ".phead .lede", ".phead .ctas", ".phead-pic", ".intake", ".who li", ".feats li", ".five li", ".faq details", ".movein", ".both", ".draft", ".safe li", ".calc", ".tk-s", ".wt", ".reps", ".pos", ".pains li", ".po-ph"];
    groups.forEach(g => $$(g).forEach((e, i) => { e.classList.add("rv"); e.style.setProperty("--i", g.includes(">*") || / (li|article)$/.test(g) || g === ".pq-i" ? i % 8 : 0); }));
    const ro = new IntersectionObserver(es => es.forEach(e => { if (!e.isIntersecting && e.boundingClientRect.top > 0) return; e.target.classList.add("in"); ro.unobserve(e.target); setTimeout(() => e.target.classList.remove("rv", "rw"), 2200); }), { rootMargin: "0px 0px -12% 0px" });
    $$(".rv,.rw").forEach(e => ro.observe(e));

    parts.forEach(play => play());

    /* Tied to the scroll: the app screen stands up, phones and photos drift */
    const app = $(".shot-d"), ph = $(".app-b .ph"), ph1 = $(".phs .ph"), even = $$(".trades li:nth-child(even)"), odd = $$(".trades li:nth-child(odd)");
    const wide = matchMedia("(min-width:1100px)"), cl = n => Math.min(1, Math.max(0, n));
    const scrub = [
      app && [app, .95, .25, k => { app.style.transform = k < 1 ? `perspective(90rem) rotateX(${18 * (1 - k)}deg) scale(${.84 + .16 * k}) translateY(${4 * (1 - k)}rem)` : ""; }],
      ph && [$(".app-b"), 1.1, .35, k => { ph.style.transform = k < 1 ? `translateY(${9 * (1 - k)}rem) rotate(${5 * (1 - k)}deg)` : ""; }],
      ph1 && [$(".phs"), 1.05, .45, k => { ph1.style.transform = k < 1 ? `translateY(${5 * (1 - k)}rem)` : ""; }],
      $(".trades") && [$(".trades"), 1, .1, k => { const v = wide.matches ? 3.5 * (1 - k) : 0; even.forEach(e => e.style.translate = v ? `0 ${v * 1.6}rem` : ""); odd.forEach(e => e.style.translate = v ? `0 ${v * .3}rem` : ""); }],
    ].filter(Boolean).map(([ref, a, b, f]) => ({ ref, a, b, f, p: -1, g: 0 }));
    let sraf = 0;
    const sgoal = () => { const vh = innerHeight; scrub.forEach(s => { const t = top(s.ref) / vh; s.g = cl((s.a - t) / (s.a - s.b)); if (s.p < 0) { s.p = s.g; s.f(s.p); } }); if (!sraf) sraf = requestAnimationFrame(stick); };
    const top = e => { let y = -scrollY; for (; e; e = e.offsetParent) y += e.offsetTop; return y; };
    const stick = () => { sraf = 0; let more = false; scrub.forEach(s => { const d = s.g - s.p; if (!d) return; s.p = Math.abs(d) < .001 ? s.g : s.p + d * .14; s.f(s.p); more = more || s.p !== s.g; }); if (more) sraf = requestAnimationFrame(stick); };
    addEventListener("scroll", sgoal, { passive: true }); addEventListener("resize", sgoal); sgoal();
  };

  /* Play and pause */
  const mb = document.createElement("button"); mb.type = "button"; mb.className = "mbtn"; mb.id = "motionBtn"; $(".hdr-right").prepend(mb);
  const paintMb = () => { const big = still; mb.classList.toggle("wide", big); mb.setAttribute("aria-label", moving ? "Pause animations" : "Play animations"); mb.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="${moving ? "M4 2.500h3v11H4zM9 2.500h3v11H9z" : "M4.500 2.300v11.400L13.500 8z"}"/></svg>${big ? "<span>Play animations</span>" : ""}`; };
  mb.addEventListener("click", () => {
    if (still) { still = false; moving = true; startMotion(); onceEls.forEach(s => s.classList.add("play")); }
    else { moving = !moving; scenesOn.forEach(s => moving ? s.go() : s.stop()); }
    document.documentElement.classList.toggle("paused", !moving); paintMb(); mbHook();
  });
  paintMb(); if (!still) startMotion();
})();
