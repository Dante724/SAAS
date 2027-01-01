/* Teckli Mock 1. No libraries, no requests. The page is complete without this file. */
(() => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  let still = matchMedia("(prefers-reduced-motion: reduce)").matches, moving = !still;
  const usd = n => "$" + n.toFixed(2);
  const pressed = (b, on) => b.setAttribute("aria-pressed", on);
  const isOn = b => b.getAttribute("aria-pressed") === "true";
  const status = (el, s, t) => { const flip = el.textContent !== t; el.dataset.s = s; el.textContent = t; if (flip && moving) el.animate([{ transform: "rotateX(-90deg)" }, { transform: "none" }], { duration: 380, easing: "cubic-bezier(.16,1,.3,1)" }); };
  document.documentElement.classList.add("js");

  /* ── Mock notes, demo dialog, menu ── */
  $("#yr").textContent = new Date().getFullYear();
  const note = $("#note"); let noteT;
  const say = t => { note.textContent = t; note.classList.add("on"); clearTimeout(noteT); noteT = setTimeout(() => note.classList.remove("on"), 3200); };
  $$("[data-live]").forEach(b => b.addEventListener("click", () => say(`Design mock. On the live site this opens ${b.dataset.live}.`)));
  const demo = $("#demo"), form = $("#demoForm"), ok = $("#demoOk");
  $$("[data-demo]").forEach(b => b.addEventListener("click", () => { form.hidden = false; ok.hidden = true; demo.showModal(); }));
  $("[data-close]").addEventListener("click", () => demo.close());
  demo.addEventListener("click", e => { if (e.target === demo) demo.close(); });
  form.addEventListener("submit", e => { e.preventDefault(); form.reset(); form.hidden = true; ok.hidden = false; });
  const menu = $("#menuBtn"), nav = $("#nav");
  const setMenu = on => { nav.classList.toggle("on", on); menu.setAttribute("aria-expanded", on); };
  menu.addEventListener("click", () => setMenu(menu.getAttribute("aria-expanded") !== "true"));
  nav.addEventListener("click", e => e.target.closest("a") && setMenu(false));
  addEventListener("keydown", e => { if (e.key === "Escape" && nav.classList.contains("on")) { setMenu(false); menu.focus(); } });

  /* ── Hero: one sample job per trade ── */
  const P = "../assets/photos/";
  const JOBS = {
    phone: { pic: "iphone-mat-960", alt: "An iPhone taken apart on a blue repair mat", name: "Apple iPhone\u00a014\u00a0Pro", id: "WO-1042", who: ["Alex", "a"], st: ["diag", "Estimate"], q: "Dropped it in the pool. Won't charge, screen flickers.", lines: [["Liquid-damage diagnostic", 49], ["Ultrasonic board clean", 65], ["Charging port flex", 89], ["Display assembly, OEM grade", 279]] },
    car: { pic: "mechanic-stool-960", alt: "A mechanic working on the front brake of a pickup", pos: "50% 45%", name: "2019 Honda CR-V", id: "WO-1047", who: ["Jordan", "j"], st: ["parts", "Waiting parts"], q: "Grinding when I brake, and it pulls left.", lines: [["Brake inspection", 45], ["Front pads and rotors", 289], ["Caliper service", 95]] },
    boat: { pic: "boat-engine-960", alt: "A mechanic working on an outboard engine on the water", pos: "50% 35%", name: "19 ft center console", id: "WO-1056", who: ["Alex", "a"], st: ["ready", "Ready"], q: "Won't idle, and it stalls in gear.", lines: [["Engine diagnostic", 120], ["Fuel system service", 185], ["Fuel filter and water separator", 64], ["Spark plugs", 48]] },
    engine: { pic: "generator-yard-960", alt: "A portable generator with its engine exposed", name: "Portable generator", id: "WO-1051", who: ["Sam", "m"], st: ["repair", "In repair"], q: "Won't start after winter.", lines: [["Engine diagnostic", 45], ["Carburetor clean", 75], ["Spark plug and fuel filter", 28], ["Oil change", 36]] },
    suit: { pic: "tailor-fitting-1280", alt: "A tailor measuring a customer in a suit shop", pos: "50% 54%", name: "Two-piece suit", id: "WO-1060", who: ["Jordan", "j"], st: ["new", "New"], q: "The jacket is loose, and the sleeves and pants are long.", lines: [["Take in jacket sides", 45], ["Shorten sleeves", 40], ["Hem pants", 18]] },
    watch: { pic: "watch-bench-1280", alt: "A watch movement on the bench beside fine tweezers", name: "Automatic wristwatch", id: "WO-1058", who: ["Sam", "m"], st: ["repair", "In repair"], q: "Loses ten minutes a day, and the glass is scratched.", lines: [["Movement service", 180], ["New crystal", 45], ["Gaskets and pressure test", 35]] },
  };
  const stage = $("#heroStage"), job = $("#heroJob"), send = $("#hjSend"), toast = $("#heroToast"), cur = $("#heroCur");
  const pickers = $$("[data-job]"); let now = "phone", timers = [], decoded = {};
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
    const pic = $("#hjPic"), src = P + j.pic + ".webp";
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

  /* ── Home screen views ── */
  const dtabs = $$(".dtabs button"), views = $$(".dv");
  const openView = (i, focus) => {
    dtabs.forEach((t, n) => { t.setAttribute("aria-selected", n === i); t.tabIndex = n === i ? 0 : -1; views[n].hidden = n !== i; views[n].classList.toggle("play", n === i); });
    if (focus) dtabs[i].focus({ preventScroll: true });
    if (moving) $$(".ring b", views[i]).forEach(b => { const n = +b.dataset.n, pc = b.textContent.includes("%") ? "%" : "", t0 = performance.now(), id = b.run = {}; const step = t => { if (b.run !== id) return; const k = Math.min(1, Math.max(0, (t - t0) / 1300)); b.textContent = Math.round(n * (1 - Math.pow(1 - k, 3))) + pc; if (k < 1) requestAnimationFrame(step); }; requestAnimationFrame(step); });
  };
  dtabs.forEach((t, i) => {
    t.addEventListener("click", () => openView(i));
    t.addEventListener("keydown", e => { const k = { ArrowRight: i + 1, ArrowLeft: i + 2, Home: 0, End: 2 }[e.key]; if (k !== undefined) { e.preventDefault(); openView(k % 3, true); } });
  });
  openView(0);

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

  /* ── Time clock ── */
  const pad = n => String(n).padStart(2, "0");
  let shift = 2 * 3600 + 14 * 60 + 2, jt = 38 * 60 + 1, inS = true, inJ = true;
  const paint = () => { $("#ckT").textContent = `${Math.floor(shift / 3600)}:${pad(Math.floor(shift / 60) % 60)}:${pad(shift % 60)}`; $("#jtT").textContent = `${pad(Math.floor(jt / 60))}:${pad(jt % 60)}`; };
  const state = () => { $("#ckBtn").textContent = inS ? "Clock out" : "Clock in"; $("#ckNote").textContent = inS ? "Clocked in at 8:28 am" : "Clocked out"; $("#jtBtn").textContent = inJ ? "Pause" : "Resume"; $("#jtS").textContent = inJ ? "Running" : "Paused"; };
  setInterval(() => { if (document.hidden) return; if (inS) shift++; if (inJ) jt++; if (inS || inJ) paint(); }, 1000);
  $("#ckBtn").addEventListener("click", () => { inS = !inS; if (!inS) inJ = false; state(); });
  $("#jtBtn").addEventListener("click", () => { inJ = !inJ; if (inJ) inS = true; state(); });

  /* ── Pricing ── */
  $$("#bill button").forEach(b => b.addEventListener("click", () => {
    const y = b.dataset.y === "1", f = n => { const v = y ? n * 10 / 12 : n; return "$" + (Number.isInteger(v) ? v : v.toFixed(2)); };
    $$("#bill button").forEach(x => pressed(x, x === b));
    $$("#plans article").forEach((a, i) => { if (moving) $(".price b", a).animate([{ transform: `translateY(${y ? "" : "-"}1.25rem)`, opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 500, delay: i * 70, easing: "cubic-bezier(.16,1,.3,1)", fill: "backwards" }); const m = +a.dataset.m; $(".price b", a).textContent = f(m); $(".bn", a).textContent = y ? `Billed $${(m * 10).toLocaleString("en-US")} a year, you save $${m * 2}` : "Month to month, no contract"; });
    $$("#plans [data-x]").forEach(x => { x.textContent = f(+x.dataset.x); });
  }));

  /* ── Play a scene once, when it comes into view ── */
  const scenes = [$("#checkin"), $("#schedule"), $("#tracker"), $(".faces")];
  if (still || !("IntersectionObserver" in window)) scenes.forEach(s => s.classList.add("play"));
  else { const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add("play"); io.unobserve(e.target); } }), { threshold: .3 }); scenes.forEach(s => io.observe(s)); }

  /* ── Pieces come together, tied to the scroll ── */
  let mbHook = () => {};
  const asm = $("#pieces"), sheet = $("#sheet"), head = $("#asmHead"), bg = $(".sheet-bg"), pcs = $$(".pc");
  const big = matchMedia("(min-width:1000px) and (min-height:640px)");
  let st, sw = innerWidth; addEventListener("resize", () => { if (innerWidth === sw) return; sw = innerWidth; clearTimeout(st); st = setTimeout(steady, 150); });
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

  const startMotion = () => {
    document.documentElement.classList.add("mo", "opening"); setTimeout(() => document.documentElement.classList.remove("opening"), 2600); toast.style.transition = "none"; setTimeout(() => { toast.style.transition = ""; }, 400);

    /* Headlines rise word by word, blocks follow */
    const words = el => { [...el.childNodes].forEach(n => { if (n.nodeType !== 3 || !n.data.trim()) return; const f = document.createDocumentFragment(); n.data.split(/([ \n]+)/).forEach(t => { if (!t) return; if (/^[ \n]+$/.test(t)) return f.append(" "); const s = document.createElement("span"); s.className = "wd"; s.textContent = t; f.append(s); }); n.replaceWith(f); }); $$(".wd", el).forEach((s, i) => s.style.setProperty("--i", i)); };
    $$(".title,#indTitle,#startTitle").forEach(t => { words(t); t.classList.add("rw"); });
    const groups = [".head .lede", "#industries>.wrap>.lede", ".pills", ".panels", ".bill", ".app-copy>*", ".pq-i", ".pcar", ".slab", ".icons li", ".trades li", ".plans article", ".proms li", ".end .lede", ".end .ctas", "#tracker"];
    groups.forEach(g => $$(g).forEach((e, i) => { e.classList.add("rv"); e.style.setProperty("--i", g.includes(">*") || / (li|article)$/.test(g) || g === ".pq-i" ? i % 8 : 0); }));
    const ro = new IntersectionObserver(es => es.forEach(e => { if (!e.isIntersecting && e.boundingClientRect.top > 0) return; e.target.classList.add("in"); ro.unobserve(e.target); setTimeout(() => e.target.classList.remove("rv", "rw"), 2200); }), { rootMargin: "0px 0px -12% 0px" });
    $$(".rv,.rw").forEach(e => ro.observe(e));

    /* Hero: cards fly into the home screen, its numbers change, and the team clears the list */
    {
      const dme = actor($(".dash"), "Alex"), money = n => "$" + Math.round(n).toLocaleString("en-US"), big = matchMedia("(min-width:1100px)"), shown = e => e && e.getClientRects().length > 0;
      const ov = $("#v0"), nums = { ahead: $(".num em", ov), goal: $(".gs>div", ov), due: $(".st4 p:last-child b", ov) }, todo = $$(".need li", ov), est = $$("#v1 .c2")[3], alex = $$(".tb li")[1].children;
      const keep = [...todo, $(".donut", est), $(".key", est)].map(e => [e, e.innerHTML, e.className]);
      const arc = (c, r, from, pc) => {
        const len = 2 * Math.PI * r, gap = r === 40 ? 1.2 : 0;
        c.setAttribute("stroke-dasharray", (len * pc / 100 - gap).toFixed(2) + " " + len.toFixed(2));
        if (gap) c.setAttribute("stroke-dashoffset", (-len * from / 100).toFixed(2));
      };
      const setSales = v => {
        const up = v - 51262, b = $(".ring b", nums.goal), p = up ? 69 : 68;
        $("#dSales").tw = 0; $("#dSales").textContent = money(v);
        nums.ahead.textContent = money(9423 + up) + " ahead of last month"; nums.due.textContent = money(48414 - up);
        $(".ring+div em", nums.goal).textContent = money(23738 - up) + " to go";
        b.run = 0; b.dataset.n = p; b.textContent = p + "%"; arc($(".v", nums.goal), 26, 0, p);
      };
      const pop = e => e.animate([{}, { transform: "scale(1.14)" }, {}], { duration: 520, easing: OUT });
      const cards = $$(".fc"), rests = c => big.matches && !c.matches(".f2");
      const back = c => { if (!c.fly) return; c.fly.cancel(); c.fly = 0; if (rests(c)) an(c, { opacity: 0, transform: "translateY(2.5rem) scale(.8)" }, 0, 900); };
      const fly = async (w, c, to) => {
        if (!shown(to)) return false;
        if (!rests(c)) { c.fly = c.animate([{ opacity: 0, transform: "translateY(3rem) scale(.8)" }, { opacity: 1, transform: "none" }], { duration: 600, easing: OUT, fill: "forwards" }); await w(1500); }
        const a = c.getBoundingClientRect(), b = to.getBoundingClientRect(), x = b.left + b.width / 2 - a.left - a.width / 2, y = b.top + b.height / 2 - a.top - a.height / 2;
        const at = (k, s) => "translate(" + x * k + "px," + y * k + "px) scale(" + s + ")";
        if (c.fly) c.fly.cancel();
        c.fly = c.animate([{ opacity: 1, transform: "none", easing: OUT }, { opacity: 1, transform: "translateY(-1.25rem) scale(1.05)", offset: .3, easing: IO }, { opacity: 1, transform: at(.92, .38), offset: .9 }, { opacity: 0, transform: at(1, .2) }], { duration: 1250, fill: "forwards" });
        await w(1130); return true;
      };
      const tick = async (w, li, text, label) => {
        if (!shown($("span", li))) return;
        await dme.press(w, $("span", li)); li.className = "grn"; $("b", li).textContent = text; $("span", li).textContent = label; pop($("span", li)); await w(1100);
      };
      const reset = () => { dme.hide(); keep.forEach(([e, h, c]) => { e.innerHTML = h; e.className = c; }); alex[1].textContent = "4"; alex[3].textContent = "16"; setSales(51262); };
      let fresh = true;
      scene($("#dash"), [$("#dash")], async w => {
        openView(0);
        if (fresh) { fresh = false; tween($("#dSales"), 0, 51262, 2000, money); }
        for (;;) {
          await w(2900);
          if (await fly(w, cards[0], $("#dSales"))) { setSales(51744); tween($("#dSales"), 51262, 51744, 700, money); pop($("#dSales")); pop(nums.due); }
          await w(1100); dme.name("Sam"); await tick(w, todo[0], "8 work orders reassigned", "Done"); await tick(w, todo[2], "7 customers told", "Sent");
          dme.name("Alex"); await dme.press(w, dtabs[1], .55); openView(1); back(cards[0]); await w(500); dme.hide(); await w(1900);
          if (await fly(w, cards[1], $(".donut", est))) {
            const c = $$("circle", est), k = $$(".key b", est);
            arc(c[0], 40, 0, 63); arc(c[1], 40, 63, 22.2); arc(c[2], 40, 85.2, 14.8);
            $(".donut b", est).textContent = "63%"; k[0].textContent = "17"; k[1].textContent = "6"; pop($(".donut", est)); pop(k[0]);
          }
          await w(2000); await dme.press(w, dtabs[2], .55); openView(2); back(cards[1]); await w(500); dme.hide(); await w(1700);
          if (await fly(w, cards[2], alex[3])) { alex[3].textContent = "17"; alex[1].textContent = "3"; pop(alex[3]); pop(alex[1]); }
          await w(2400); await dme.press(w, dtabs[0], .55); reset(); openView(0); back(cards[2]); await w(500);
        }
      }, () => { reset(); cards.forEach(back); }, .2);
      $(".hero").addEventListener("pointermove", e => {
        if (!moving || e.pointerType !== "mouse") return;
        const f = $(".flo"); f.style.setProperty("--mx", (e.clientX / innerWidth - .5) * 2); f.style.setProperty("--my", (e.clientY / innerHeight - .5) * 2);
      });
    }

    /* Every trade takes a turn */
    const order = ["phone", "car", "boat", "engine", "suit", "watch"], bars = {}; $$(".chip").forEach(c => bars[c.dataset.job] = bar(c));
    let first = true; const rows = () => $$(".bl-r");
    scene($("#door"), [$("#chips"), $("#heroList"), send], async w => {
      job.setAttribute("aria-live", "off");
      if (first) { first = false; bars.phone(6600); await w(1500); timers.forEach(clearTimeout); timers = []; perform(); await w(5100); }
      for (;;) {
        bars[now](0); const k = order[(order.indexOf(now) + 1) % order.length]; show(k); bars[k](6400);
        await w(4400); const o = rows().find(r => r.dataset.job !== k && $(".st", r).textContent === "In repair"); if (o) status($(".st", o), "ready", "Ready");
        await w(2000);
      }
    }, () => { Object.values(bars).forEach(b => b(0)); job.setAttribute("aria-live", "polite"); }, .25);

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

    /* Closing: the customer watches the job move */
    const tr = $("#tracker"), th = $(".tr-h", tr), li = $$(".tl li", tr), say4 = ["checked in.", "approved.", "being repaired.", "ready for pickup."];
    const at = n => { li.forEach((e, i) => { e.className = i < n ? "ok" : i === n ? "now" : "todo"; }); th.textContent = `Your iPhone\u00a014\u00a0Pro is ${say4[n]}`; th.animate([{ opacity: 0, transform: "translateY(.75rem)" }, {}], { duration: 450, easing: OUT }); li[n].animate([{ transform: "translateX(-.5rem)", opacity: .3 }, {}], { duration: 450, easing: OUT }); };
    const done = () => { li.forEach((e, i) => { e.className = i < 3 ? "ok" : "now"; }); th.textContent = "Your iPhone\u00a014\u00a0Pro is ready for pickup."; };
    scene(tr, [], async w => { await w(700); for (;;) { for (let n = 0; n < 4; n++) { at(n); await w(1500); } await w(3200); } }, done, .4);

    /* Small loops: tour icons take turns, the round photos change */
    const ic = $$(".icons svg");
    scene($(".icons"), [], async w => { await w(1200); for (let i = 0; ; i = (i + 1) % ic.length) { ic[i].animate([{ transform: "none" }, { transform: "translateY(-.375rem) scale(1.18) rotate(-7deg)", offset: .35 }, { transform: "none" }], { duration: 900, easing: IO }); await w(650); } }, () => {}, .2);
    const fs = $$(".faces img"), pool = $$(".chip img").map(i => i.src), base = fs.map(i => i.src);
    scene($("#indTitle"), [], async w => { await w(2000); for (let n = 0; ; n++) { const f = fs[n % 3], a = f.animate([{}, { transform: "scale(0)" }], { duration: 260, easing: IO, fill: "forwards" }); await w(270); f.src = pool[(n * 2 + 1) % 6]; f.style.objectPosition = "50% 50%"; a.cancel(); f.animate([{ transform: "scale(0)" }, {}], { duration: 420, easing: OUT }); await w(900); } }, () => fs.forEach((f, i) => { f.src = base[i]; f.style.objectPosition = ""; }), .5);

    /* Tied to the scroll: the app screen stands up, phones and photos drift */
    const app = $(".shot-d"), ph = $(".app-b .ph"), ph1 = $(".phs .ph"), even = $$(".trades li:nth-child(even)"), odd = $$(".trades li:nth-child(odd)");
    const wide = matchMedia("(min-width:1100px)"), cl = n => Math.min(1, Math.max(0, n));
    const scrub = [
      [app, .95, .25, k => { app.style.transform = k < 1 ? `perspective(90rem) rotateX(${18 * (1 - k)}deg) scale(${.84 + .16 * k}) translateY(${4 * (1 - k)}rem)` : ""; }],
      [$(".app-b"), 1.1, .35, k => { ph.style.transform = k < 1 ? `translateY(${9 * (1 - k)}rem) rotate(${5 * (1 - k)}deg)` : ""; }],
      [$(".phs"), 1.05, .45, k => { ph1.style.transform = k < 1 ? `translateY(${5 * (1 - k)}rem)` : ""; }],
      [$(".trades"), 1, .1, k => { const v = wide.matches ? 3.5 * (1 - k) : 0; even.forEach(e => e.style.translate = v ? `0 ${v * 1.6}rem` : ""); odd.forEach(e => e.style.translate = v ? `0 ${v * .3}rem` : ""); }],
    ].map(([ref, a, b, f]) => ({ ref, a, b, f, p: -1, g: 0 }));
    let sraf = 0;
    const sgoal = () => { const vh = innerHeight; scrub.forEach(s => { const t = top(s.ref) / vh; s.g = cl((s.a - t) / (s.a - s.b)); if (s.p < 0) { s.p = s.g; s.f(s.p); } }); if (!sraf) sraf = requestAnimationFrame(stick); };
    const top = e => { let y = -scrollY; for (; e; e = e.offsetParent) y += e.offsetTop; return y; };
    const stick = () => { sraf = 0; let more = false; scrub.forEach(s => { const d = s.g - s.p; if (!d) return; s.p = Math.abs(d) < .001 ? s.g : s.p + d * .14; s.f(s.p); more = more || s.p !== s.g; }); if (more) sraf = requestAnimationFrame(stick); };
    addEventListener("scroll", sgoal, { passive: true }); addEventListener("resize", sgoal); sgoal();
    initPieces();
  };

  /* Play and pause */
  const mb = document.createElement("button"); mb.type = "button"; mb.className = "mbtn"; mb.id = "motionBtn"; $(".hdr-right").prepend(mb);
  const paintMb = () => { const big = still; mb.classList.toggle("wide", big); mb.setAttribute("aria-label", moving ? "Pause animations" : "Play animations"); mb.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="${moving ? "M4 2.500h3v11H4zM9 2.500h3v11H9z" : "M4.500 2.300v11.400L13.500 8z"}"/></svg>${big ? "<span>Play animations</span>" : ""}`; };
  mb.addEventListener("click", () => {
    if (still) { still = false; moving = true; startMotion(); scenes.forEach(s => s.classList.add("play")); }
    else { moving = !moving; scenesOn.forEach(s => moving ? s.go() : s.stop()); }
    document.documentElement.classList.toggle("paused", !moving); paintMb(); mbHook();
  });
  paintMb(); if (!still) startMotion();
})();
