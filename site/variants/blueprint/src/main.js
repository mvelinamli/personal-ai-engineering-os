import "./style.css";
import { dicts, REPO_URL } from "./content";
import { createScene } from "./scene";
const NSHEET = 10;
const DATE = "2026-12-16";
const DWG = "AIOS-BP-001";
const ZONE = ["A1", "B1", "C2", "D2", "E3", "F3", "G4", "H4", "B5", "C6"];
const $ = (id) => document.getElementById(id);
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
function initialLang() {
    const q = new URLSearchParams(location.search).get("lang");
    if (q === "en" || q === "tr")
        return q;
    try {
        const s = localStorage.getItem("aios-bp-lang");
        if (s === "en" || s === "tr")
            return s;
    }
    catch { /* storage blocked */ }
    return (navigator.language || "en").toLowerCase().startsWith("tr") ? "tr" : "en";
}
let lang = initialLang();
const T = (k) => dicts[lang][k] ?? dicts.en[k] ?? k;
const pad = (n) => String(n).padStart(2, "0");
const rev = (i) => String.fromCharCode(65 + i);
function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls)
        e.className = cls;
    if (text !== undefined)
        e.textContent = text;
    return e;
}
// ---- frame zones ----------------------------------------------------------
function buildZones() {
    const zx = $("zx"), zy = $("zy");
    for (const ch of "ABCDEFGH")
        zx.appendChild(el("span", "", ch));
    for (let i = 1; i <= 6; i++)
        zy.appendChild(el("span", "", String(i)));
}
// ---- sheets ---------------------------------------------------------------
const main = $("sheets");
let sheetEls = [];
function buildSheets() {
    main.textContent = "";
    sheetEls = [];
    for (let i = 0; i < NSHEET; i++) {
        const sec = el("section", "sheet");
        sec.id = `sheet-${pad(i + 1)}`;
        sec.dataset.i = String(i);
        const hid = `${sec.id}-h`;
        sec.setAttribute("aria-labelledby", hid);
        const inn = el("div", "sheet-in");
        const eb = el("p", "eyebrow");
        eb.append(el("span", "", `${T("tb.sheet")} ${pad(i + 1)}/${NSHEET}`), el("span", "", `${T(`s.${i}.name`)}`), el("span", "", ZONE[i]));
        inn.appendChild(eb);
        const h = el(i === 0 ? "h1" : "h2", "title", T(`h.${i}`));
        h.id = hid;
        inn.appendChild(h);
        inn.appendChild(el("p", "body", T(`b.${i}`)));
        const items = T(`p.${i}`).split("|");
        const ol = el("ol", "parts");
        items.forEach((txt, k) => {
            const li = el("li");
            const num = i === 9 ? k + 1 : k === 0 && i < 9 ? i + 1 : 0;
            li.appendChild(el("span", num ? "bub" : "dash", num ? pad(num) : "-"));
            li.appendChild(el("span", "", txt));
            ol.appendChild(li);
        });
        inn.appendChild(ol);
        inn.appendChild(el("p", "fignote", T(`n.${i}`)));
        if (i === 0) {
            const cue = el("p", "cue", T("cue"));
            cue.appendChild(el("span", "cue-arrow"));
            inn.appendChild(cue);
        }
        if (i === 9)
            buildFinale(inn);
        sec.appendChild(inn);
        main.appendChild(sec);
        sheetEls.push(sec);
    }
}
function buildFinale(inn) {
    inn.appendChild(el("h3", "sub", T("inst.h")));
    const wrap = el("div", "code-wrap");
    const pre = el("pre", "code");
    const code = el("code", "", T("inst.cmd"));
    pre.appendChild(code);
    pre.tabIndex = 0;
    const btn = el("button", "copy", T("copy"));
    btn.type = "button";
    btn.addEventListener("click", () => {
        void navigator.clipboard?.writeText(T("inst.cmd")).then(() => {
            btn.textContent = T("copied");
            window.setTimeout(() => { btn.textContent = T("copy"); }, 1600);
        });
    });
    wrap.append(pre, btn);
    inn.appendChild(wrap);
    inn.appendChild(el("p", "small", T("inst.alt")));
    inn.appendChild(el("p", "small", T("inst.conn")));
    inn.appendChild(el("h3", "sub", T("bom.h")));
    const tbl = el("table", "bom");
    const head = el("tr");
    for (const k of ["bom.l", "bom.m", "bom.n"])
        head.appendChild(el("th", "", T(k)));
    const thead = el("thead");
    thead.appendChild(head);
    tbl.appendChild(thead);
    const tb = el("tbody");
    for (let i = 0; i < 5; i++) {
        const [a, b, c] = T(`bom.${i}`).split("|");
        const tr = el("tr");
        tr.append(el("td", "", `${i}  ${a}`), el("td", "mono", b), el("td", "", c));
        tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    const scroller = el("div", "tscroll");
    scroller.appendChild(tbl);
    inn.appendChild(scroller);
    inn.appendChild(el("h3", "sub", T("gn.h")));
    const ol = el("ol", "notes");
    for (let i = 0; i < 8; i++)
        ol.appendChild(el("li", "", T(`gn.${i}`)));
    inn.appendChild(ol);
    const end = el("div", "end");
    end.appendChild(el("p", "end-line", T("end.line")));
    const a = el("a", "end-cta", T("end.cta"));
    a.href = REPO_URL;
    a.rel = "noopener";
    end.appendChild(a);
    inn.appendChild(end);
}
// ---- title block / revisions ---------------------------------------------
const tbEl = $("titleblock");
const miniEl = $("tbmini");
const revEl = $("revs");
let tbSheet, tbName, tbRev, tbBar, miniTxt;
function buildTitleBlock() {
    tbEl.textContent = "";
    const t1 = el("div", "tb-title");
    t1.append(el("b", "", T("tb.title")), el("span", "", T("tb.sub")));
    tbName = el("div", "tb-name");
    const grid = el("div", "tb-grid");
    const cell = (k, v) => {
        const c = el("div", "tb-cell");
        c.appendChild(el("i", "", T(k)));
        if (typeof v === "string")
            c.appendChild(el("span", "", v));
        else
            c.appendChild(v);
        return c;
    };
    tbRev = el("span", "", "A");
    tbSheet = el("span", "", `01 / ${NSHEET}`);
    grid.append(cell("tb.dwg", DWG), cell("tb.rev", tbRev), cell("tb.scale", T("tb.scaleV")), cell("tb.sheet", tbSheet), cell("tb.date", DATE), cell("tb.lic", T("tb.licV")));
    const bar = el("div", "tb-bar");
    tbBar = el("i");
    bar.appendChild(tbBar);
    tbEl.append(t1, tbName, grid, bar);
    miniEl.textContent = "";
    miniTxt = el("span", "", "");
    miniEl.appendChild(miniTxt);
    revEl.textContent = "";
    const h = el("div", "revs-h", T("rev.h"));
    revEl.appendChild(h);
    for (let i = 0; i < NSHEET; i++) {
        const r = el("div", "rv");
        r.dataset.i = String(i);
        r.append(el("b", "", rev(i)), el("span", "", pad(i + 1)), el("span", "", T(`rv.${i}`)));
        revEl.appendChild(r);
    }
}
let shown = -1;
function updateChrome(s) {
    const i = Math.min(NSHEET - 1, Math.max(0, Math.round(s)));
    tbBar.style.transform = `scaleX(${(s / (NSHEET - 1)).toFixed(3)})`;
    if (i === shown)
        return;
    shown = i;
    tbSheet.textContent = `${pad(i + 1)} / ${NSHEET}`;
    tbRev.textContent = rev(i);
    tbName.textContent = `${pad(i + 1)}  ${T(`s.${i}.name`)}`;
    miniTxt.textContent = `${DWG}  REV ${rev(i)}  ${pad(i + 1)}/${NSHEET}  ${T(`s.${i}.name`)}`;
    revEl.querySelectorAll(".rv").forEach((r) => {
        const k = Number(r.dataset.i);
        r.classList.toggle("on", k <= i && k >= i - 3);
        r.classList.toggle("cur", k === i);
    });
}
// ---- language -------------------------------------------------------------
function applyLangStatic() {
    document.documentElement.lang = lang;
    document.title = T("meta.title");
    document.querySelector('meta[name="description"]')?.setAttribute("content", T("meta.desc"));
    $("skip").textContent = T("skip");
    $("lang").setAttribute("aria-label", T("lang.label"));
    $("srclink").textContent = T("src");
    document.querySelectorAll("#lang button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
    });
}
function setLang(l) {
    lang = l;
    try {
        localStorage.setItem("aios-bp-lang", l);
    }
    catch { /* ignore */ }
    const u = new URL(location.href);
    u.searchParams.set("lang", l);
    history.replaceState(null, "", u);
    applyLangStatic();
    buildSheets();
    buildTitleBlock();
    shown = -1;
    scene?.setLang(T);
    measure();
    schedule();
}
document.querySelectorAll("#lang button").forEach((b) => {
    b.addEventListener("click", () => setLang(b.dataset.lang));
});
// ---- scene + scroll -------------------------------------------------------
const canvas = $("c");
const overlay = $("overlay");
const stage = document.querySelector(".stage");
let scene = null;
try {
    scene = createScene(canvas, overlay, T, reduced);
}
catch {
    stage.classList.add("nogl");
}
let centers = [];
let probeOffset = 0;
function measure() {
    const y = window.scrollY;
    const mob = window.matchMedia("(max-width: 900px)").matches;
    centers = sheetEls.map((s) => {
        const r = s.getBoundingClientRect();
        return mob ? r.top + y + 70 : r.top + y + r.height / 2;
    });
    const sr = canvas.getBoundingClientRect();
    const st = stage.getBoundingClientRect();
    const mobile = window.matchMedia("(max-width: 900px)").matches;
    probeOffset = mobile ? st.bottom + 40 : window.innerHeight * 0.5;
    if (scene) {
        scene.resize(sr.width, sr.height);
    }
    dirty = true;
}
function scrollToS() {
    const p = window.scrollY + probeOffset;
    if (!centers.length)
        return 0;
    if (p <= centers[0])
        return 0;
    for (let i = 0; i < centers.length - 1; i++) {
        if (p < centers[i + 1])
            return i + (p - centers[i]) / (centers[i + 1] - centers[i]);
    }
    return centers.length - 1;
}
let target = 0, disp = 0, raf = 0, last = 0, dirty = true, visible = true;
function tick(now) {
    raf = 0;
    const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;
    target = scrollToS();
    if (reduced)
        disp = Math.round(target);
    else {
        disp += (target - disp) * (1 - Math.exp(-dt * 9));
        if (Math.abs(target - disp) < 0.002)
            disp = target;
    }
    scene?.render(disp);
    updateChrome(disp);
    const busy = disp !== target;
    if (busy || dirty) {
        dirty = false;
        if (busy)
            schedule();
    }
}
function schedule() {
    if (raf || !visible || document.hidden)
        return;
    raf = requestAnimationFrame(tick);
}
function onScroll() {
    if (reduced) {
        const n = Math.round(scrollToS());
        if (n === Math.round(disp) && !dirty)
            return;
    }
    schedule();
}
// ---- boot -----------------------------------------------------------------
buildZones();
applyLangStatic();
buildSheets();
buildTitleBlock();
scene?.setLang(T);
measure();
if (location.hash)
    document.getElementById(location.hash.slice(1))?.scrollIntoView();
measure();
target = scrollToS();
disp = reduced ? Math.round(target) : target;
last = performance.now();
schedule();
window.addEventListener("scroll", onScroll, { passive: true });
let rz = 0;
window.addEventListener("resize", () => {
    window.clearTimeout(rz);
    rz = window.setTimeout(() => { measure(); schedule(); }, 80);
});
if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => { window.clearTimeout(rz); rz = window.setTimeout(() => { measure(); schedule(); }, 120); }).observe(main);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) {
    dirty = true;
    schedule();
} });
if ("fonts" in document)
    void document.fonts.ready.then(() => { measure(); schedule(); });
window.addEventListener("load", () => { measure(); schedule(); });
if (typeof IntersectionObserver !== "undefined") {
    new IntersectionObserver((e) => { visible = e[0]?.isIntersecting ?? true; if (visible) {
        dirty = true;
        schedule();
    } }).observe(stage);
}
window.addEventListener("pagehide", () => { cancelAnimationFrame(raf); raf = 0; scene?.dispose(); scene = null; });
window.addEventListener("pageshow", (e) => {
    if (e.persisted)
        location.reload();
});
