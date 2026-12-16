import "./style.css";
import { content } from "./content";
import { createScene } from "./scene";
const REPO = "https://github.com/mvelinamli/personal-ai-engineering-os";
const KEY = "aios-workshop-lang";
const NS = 10;
const $ = (id) => {
    const el = document.getElementById(id);
    if (!el)
        throw new Error(`missing #${id}`);
    return el;
};
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const wide = window.matchMedia("(min-width: 900px)");
/* ---------- language ---------- */
function pickLang() {
    const q = new URLSearchParams(location.search).get("lang");
    if (q === "en" || q === "tr")
        return q;
    try {
        const s = localStorage.getItem(KEY);
        if (s === "en" || s === "tr")
            return s;
    }
    catch {
        /* storage may be blocked */
    }
    return (navigator.language || "en").toLowerCase().startsWith("tr") ? "tr" : "en";
}
let lang = pickLang();
/* ---------- DOM build ---------- */
const main = $("story");
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const sections = [];
const rulerItems = [];
function buildSections() {
    for (let i = 0; i < NS; i++) {
        const sec = document.createElement("section");
        sec.className = "st" + (i === 0 ? " st-hero" : "") + (i === NS - 1 ? " st-end" : "");
        sec.id = `s${i}`;
        sec.setAttribute("aria-labelledby", `h${i}`);
        sec.innerHTML = `
      <article class="tag t${i % 4}">
        <span class="hole" aria-hidden="true"></span>
        <span class="tape" aria-hidden="true"></span>
        <p class="k"><span class="no"></span><span class="kt"></span></p>
        <h${i === 0 ? 1 : 2} id="h${i}" class="ttl"></h${i === 0 ? 1 : 2}>
        <p class="d"></p>
        <div class="extra"></div>
        <p class="stamp" hidden></p>
        <p class="next"></p>
      </article>`;
        main.appendChild(sec);
        sections.push(sec);
    }
    const list = $("rulerList");
    for (let i = 0; i < NS; i++) {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = `#s${i}`;
        a.innerHTML = `<b>${String(i + 1).padStart(2, "0")}</b><span></span>`;
        li.appendChild(a);
        list.appendChild(li);
        rulerItems.push(a);
    }
}
function codeBlock(title, lines) {
    const copyLabel = lang === "tr" ? "kopyala" : "copy";
    const txt = lines.join("\n");
    return `<div class="cmd"><div class="cmd-h"><span>${esc(title)}</span><button type="button" class="copy" data-copy="${esc(txt).replace(/"/g, "&quot;")}">${copyLabel}</button></div><pre><code>${esc(txt)}</code></pre></div>`;
}
function renderText(c) {
    document.documentElement.lang = c.htmlLang;
    document.title = c.title;
    const setMeta = (sel, v) => document.querySelector(sel)?.setAttribute("content", v);
    setMeta('meta[name="description"]', c.desc);
    setMeta('meta[property="og:title"]', c.title);
    $("skip").textContent = c.skip;
    $("brandSub").textContent = c.brandSub;
    $("ruler").setAttribute("aria-label", c.stations);
    $("cOf").textContent = ` ${c.of} ${NS}`;
    const lb = $("lang");
    lb.textContent = c.langSwitch;
    lb.setAttribute("lang", lang === "en" ? "tr" : "en");
    lb.setAttribute("aria-label", lang === "en" ? "Türkçe'ye geç" : "Switch to English");
    $("ghTop").textContent = c.github;
    c.chapters.forEach((ch, i) => {
        const sec = sections[i];
        const q = (s) => sec.querySelector(s);
        q(".no").textContent = String(i + 1).padStart(2, "0");
        q(".kt").textContent = ch.k;
        q(".ttl").textContent = ch.t;
        q(".d").textContent = ch.d;
        const st = q(".stamp");
        if (ch.stamp) {
            st.hidden = false;
            st.textContent = ch.stamp;
        }
        else
            st.hidden = true;
        const nx = q(".next");
        nx.textContent = ch.n;
        nx.hidden = !ch.n;
        let extra = "";
        if (i === 0) {
            extra += `<ul class="chips">${c.chips.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
            extra += `<a class="go" href="#s1"><span>${esc(c.scroll)}</span><i aria-hidden="true"></i></a>`;
        }
        if (ch.list) {
            extra += `<ol class="chk">${ch.list.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>`;
        }
        if (ch.metric) {
            extra += `<p class="metric"><b>${esc(ch.metric[0])}</b><span>${esc(ch.metric[1])}</span></p>`;
        }
        if (i === NS - 1) {
            const tr = lang === "tr";
            extra += `<p class="lead">${esc(c.cta.lead)}</p>`;
            extra += codeBlock("1 / " + c.cta.step1, [
                "git clone " + REPO + ".git",
                "cd personal-ai-engineering-os",
            ]);
            extra += codeBlock("2 / " + c.cta.step2, [
                "cd daemon && uv sync",
                tr ? "uv run aios bootstrap   # ~/.aios yapılandırmasını yazar, üzerine yazmaz" : "uv run aios bootstrap   # writes ~/.aios config, never overwrites",
                tr ? "uv run aios doctor      # bulduğu sağlayıcı CLI'ları" : "uv run aios doctor      # which provider CLIs it found",
                "uv run aios serve",
            ]);
            extra += codeBlock("3 / " + c.cta.step3 + (tr ? "  (ikinci terminal)" : "  (second terminal)"), [
                "cd ui && npm ci && npm run dev",
                (tr ? "# açın: http://localhost:5173" : "# open http://localhost:5173"),
            ]);
            extra += `<p class="note">${esc(c.cta.note)}</p>`;
            extra += `<p class="links"><a class="btn" href="${REPO}" rel="noopener">${esc(c.cta.github)}</a><span class="fine">${esc(c.cta.license)} · ${esc(c.cta.local)}</span></p>`;
            const suf = lang === "tr" ? "-tr" : "";
            extra += `<figure class="photo"><img src="./run${suf}.png" width="1600" height="1000" loading="lazy" decoding="async" alt="${esc(c.cta.shotAlt)}"><figcaption>${esc(c.cta.shotCap)}</figcaption></figure>`;
        }
        q(".extra").innerHTML = extra;
        rulerItems[i].querySelector("span").textContent = ch.name;
        rulerItems[i].setAttribute("aria-label", `${i + 1}. ${ch.name}`);
    });
    updateCounter(currentIdx);
}
function updateCounter(i) {
    const c = content[lang];
    $("cNo").textContent = String(i + 1).padStart(2, "0");
    $("cName").textContent = c.chapters[i].name;
}
/* ---------- scroll to station coordinate ---------- */
let currentIdx = 0;
let scene = null;
let ticking = false;
let target = 0;
function computeFrac() {
    const vh = window.innerHeight;
    const stageH = wide.matches ? 0 : $("stage").getBoundingClientRect().bottom;
    // reference line: middle of the visible text area
    const yRef = wide.matches ? vh * 0.5 : stageH + (vh - stageH) * 0.35;
    let c = 0;
    for (let i = 0; i < NS; i++) {
        const r = sections[i].getBoundingClientRect();
        if (yRef < r.top && i === 0) {
            c = 0.5;
            break;
        }
        if (yRef >= r.top && yRef < r.bottom) {
            c = i + (yRef - r.top) / Math.max(1, r.height);
            break;
        }
        if (i === NS - 1)
            c = NS - 0.5;
    }
    // c in [0, NS]: station k centred at k + 0.5
    const x = Math.min(NS - 1, Math.max(0, c - 0.5));
    const k = Math.min(NS - 2, Math.floor(x));
    const p = x - k;
    const s = Math.min(1, Math.max(0, (p - 0.3) / 0.4));
    return Math.min(NS - 1, k + s * s * (3 - 2 * s));
}
function onScroll() {
    if (ticking)
        return;
    ticking = true;
    requestAnimationFrame(() => {
        ticking = false;
        target = computeFrac();
        scene?.setFrac(target);
        const idx = Math.round(target);
        if (idx !== currentIdx) {
            currentIdx = idx;
            updateCounter(idx);
        }
        rulerItems.forEach((a, i) => {
            if (i === idx)
                a.setAttribute("aria-current", "step");
            else
                a.removeAttribute("aria-current");
        });
        document.documentElement.style.setProperty("--prog", String(target / (NS - 1)));
        sections.forEach((s, i) => s.classList.toggle("on", Math.abs(i - target) < 0.6));
    });
}
/* ---------- init ---------- */
buildSections();
renderText(content[lang]);
$("lang").addEventListener("click", () => {
    lang = lang === "en" ? "tr" : "en";
    try {
        localStorage.setItem(KEY, lang);
    }
    catch {
        /* ignore */
    }
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    renderText(content[lang]);
    scene?.setLang(lang);
    onScroll();
});
main.addEventListener("click", (e) => {
    const b = e.target.closest("button.copy");
    if (!b)
        return;
    const txt = b.dataset.copy ?? "";
    void navigator.clipboard?.writeText(txt).then(() => {
        const old = b.textContent;
        b.textContent = lang === "tr" ? "kopyalandı" : "copied";
        setTimeout(() => {
            b.textContent = old;
        }, 1400);
    });
});
try {
    scene = createScene($("gl"), reduced);
    scene.setLang(lang);
}
catch {
    document.documentElement.classList.add("nogl");
}
if (scene) {
    const s = scene;
    const fit = () => {
        s.resize(!wide.matches);
        onScroll();
    };
    fit();
    let rt = 0;
    window.addEventListener("resize", () => {
        clearTimeout(rt);
        rt = window.setTimeout(fit, 120);
    });
    wide.addEventListener("change", fit);
    let inView = true;
    const sync = () => s.setActive(inView && document.visibilityState === "visible");
    new IntersectionObserver((es) => {
        inView = es[es.length - 1].isIntersecting;
        sync();
    }).observe(main);
    document.addEventListener("visibilitychange", sync);
    sync();
    s.renderOnce();
    window.addEventListener("pagehide", (e) => {
        if (!e.persisted)
            s.dispose();
    });
}
window.addEventListener("scroll", onScroll, { passive: true });
onScroll();
document.documentElement.classList.add("ready");
