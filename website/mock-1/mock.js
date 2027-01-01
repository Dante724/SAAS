/* Teckli Mock 1. No libraries, no requests. The page is complete without this file. */
(() => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const usd = n => "$" + n.toFixed(2);
  const pressed = (b, on) => b.setAttribute("aria-pressed", on);
  const isOn = b => b.getAttribute("aria-pressed") === "true";
  const status = (el, s, t) => { el.dataset.s = s; el.textContent = t; };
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
  const show = async k => {
    const j = JOBS[k]; timers.forEach(clearTimeout); timers = [];
    Object.keys(JOBS).forEach(x => status(cell(x), ...JOBS[x].st));
    now = k; status(cell(k), "diag", "Estimate"); pickers.forEach(b => pressed(b, b.dataset.job === k));
    toast.classList.remove("on"); cur.classList.remove("move"); cur.style.opacity = 0;
    const pic = $("#hjPic"), src = P + j.pic + ".webp";
    if (!decoded[k]) { const i = new Image(); i.src = src; try { await i.decode(); } catch {} decoded[k] = 1; if (now !== k) return; }
    pic.src = src; pic.alt = j.alt; pic.style.objectPosition = j.pos || "";
    $("#hjName").textContent = j.name; $("#hjId").textContent = j.id + " · Chris"; $("#hjQ").textContent = `“${j.q}”`;
    $("#hjWho").innerHTML = `<i class="av ${j.who[1]}">${j.who[0][0]}</i><span>${j.who[0]}</span>`; $("#curName").textContent = j.who[0];
    $("#hjLines").innerHTML = j.lines.map((l, n) => `<li style="--n:${n}"><span>${l[0]}</span><b>${usd(l[1])}</b></li>`).join("");
    $("#hjSum").textContent = $("#toastSum").textContent = usd(total(j));
    send.textContent = "Send to Chris"; send.classList.remove("is-done", "press");
    job.classList.remove("swap"); void job.offsetWidth; job.classList.add("swap");
    wait(500, perform);
  };
  pickers.forEach(b => b.addEventListener("click", () => show(b.dataset.job)));
  send.addEventListener("click", () => { if (send.classList.contains("is-done")) return; timers.forEach(clearTimeout); timers = []; cur.style.opacity = 0; sent(); });
  wait(900, perform);

  /* ── Job flow tabs ── */
  const tabs = $$("[data-tabs] [role=tab]"), panels = tabs.map(t => $("#" + t.getAttribute("aria-controls")));
  const openTab = (i, focus) => {
    tabs.forEach((t, n) => { t.setAttribute("aria-selected", n === i); t.tabIndex = n === i ? 0 : -1; panels[n].hidden = n !== i; panels[n].classList.toggle("play", n === i); });
    if (focus) tabs[i].focus({ preventScroll: true });
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => openTab(i));
    t.addEventListener("keydown", e => { const k = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key]; if (k !== undefined) { e.preventDefault(); openTab((k + tabs.length) % tabs.length, true); } });
  });
  $$("[data-go]").forEach(b => b.addEventListener("click", () => {
    openTab(+b.dataset.go, true);
    const bar = $("[data-tabs]"); if (bar.getBoundingClientRect().top < 64) bar.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
  }));
  openTab(0);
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
  openQ(0);

  /* ── Time clock ── */
  const pad = n => String(n).padStart(2, "0");
  let shift = 2 * 3600 + 14 * 60 + 2, jt = 38 * 60 + 1, inS = true, inJ = true;
  const paint = () => { $("#ckT").textContent = `${Math.floor(shift / 3600)}:${pad(Math.floor(shift / 60) % 60)}:${pad(shift % 60)}`; $("#jtT").textContent = `${pad(Math.floor(jt / 60))}:${pad(jt % 60)}`; };
  const state = () => { $("#ckBtn").textContent = inS ? "Clock out" : "Clock in"; $("#ckNote").textContent = inS ? "Clocked in at 8:28 am" : "Clocked out"; $("#jtBtn").textContent = inJ ? "Pause" : "Resume"; $("#jtS").textContent = inJ ? "Running" : "Paused"; };
  setInterval(() => { if (document.hidden) return; if (inS) shift++; if (inJ) jt++; if (inS || inJ) paint(); }, 1000);
  $("#ckBtn").addEventListener("click", () => { inS = !inS; if (!inS) inJ = false; state(); });
  $("#jtBtn").addEventListener("click", () => { inJ = !inJ; if (inJ) inS = true; state(); });

  /* ── Reports ── */
  $$("#repPick button").forEach(b => b.addEventListener("click", () => {
    if (isOn(b)) return;
    $$("#repPick button").forEach(x => pressed(x, x === b));
    $$("[data-rep]").forEach(f => { const on = f.dataset.rep === b.dataset.k; f.hidden = !on; f.classList.toggle("in", on); });
  }));

  /* ── Pricing ── */
  $$("#bill button").forEach(b => b.addEventListener("click", () => {
    const y = b.dataset.y === "1", f = n => { const v = y ? n * 10 / 12 : n; return "$" + (Number.isInteger(v) ? v : v.toFixed(2)); };
    $$("#bill button").forEach(x => pressed(x, x === b));
    $$("#plans article").forEach(a => { const m = +a.dataset.m; $(".price b", a).textContent = f(m); $(".bn", a).textContent = y ? `Billed $${(m * 10).toLocaleString("en-US")} a year, you save $${m * 2}` : "Month to month, no contract"; });
    $$("#plans [data-x]").forEach(x => { x.textContent = f(+x.dataset.x); });
  }));

  /* ── Play a scene once, when it comes into view ── */
  const scenes = [$("#checkin"), $("#schedule"), $("#tracker"), $(".faces")];
  if (still || !("IntersectionObserver" in window)) scenes.forEach(s => s.classList.add("play"));
  else { const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add("play"); io.unobserve(e.target); } }), { threshold: .3 }); scenes.forEach(s => io.observe(s)); }

  /* ── Pieces come together, tied to the scroll ── */
  const asm = $("#pieces"), sheet = $("#sheet"), head = $("#asmHead"), bg = $(".sheet-bg"), pcs = $$(".pc");
  const big = matchMedia("(min-width:1000px) and (min-height:640px)");
  if (!still) {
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
      pcs.forEach((e, i) => { const t = clamp((p - .16 - i * .03) / .5), k = 1 - ease(big.matches ? t : p), ky = big.matches ? 1 - ease(clamp(t * 1.5)) : k, a = m[i]; e.style.transform = k ? `translate(${a.dx * k}px,${a.dy * ky}px) rotate(${a.r * k}deg) scale(${1 - (1 - a.s) * k})` : ""; });
      if (big.matches) { const h = 1 - ease(clamp((p - .02) / .28)); head.style.transform = `translateY(${hy * h}px) scale(${1 + (hs - 1) * h})`; bg.style.opacity = clamp((p - .5) / .2); bg.style.transform = `scale(${.96 + .04 * clamp((p - .5) / .2)})`; }
    };
    const tick = () => { raf = 0; const d = goal - p; if (Math.abs(d) < .0005) { p = goal; draw(); return; } p += d * .16; draw(); raf = requestAnimationFrame(tick); };
    addEventListener("scroll", read, { passive: true });
    let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { measure(); openQ(pi); }, 120); });
    measure(); if (document.fonts) document.fonts.ready.then(measure);
    addEventListener("load", measure);
  } else addEventListener("resize", () => openQ(pi));
})();
