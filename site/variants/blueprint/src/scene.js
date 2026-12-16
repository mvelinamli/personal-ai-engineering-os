import * as THREE from "three";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
const INK = 0xeaf3fb;
const DIM = 0x8fb8de;
const ACC = 0xffd166;
const R2 = Math.SQRT1_2;
/** Line width in CSS px (Line2 keeps it constant on HiDPI, unlike GL_LINES). */
const LW = 1.35;
const smooth = (a, b, x) => {
    const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
    return t * t * (3 - 2 * t);
};
const clamp01 = (x) => Math.min(1, Math.max(0, x));
const lerp = (a, b, t) => a + (b - a) * t;
/** Shape scroll position so each sheet holds a plateau and moves between them. */
export function shape(s) {
    const i = Math.floor(s);
    return i + smooth(0.18, 0.82, s - i);
}
const CAMS = [
    { p: "repo", dx: -0.2, dy: 0.2, w: 12.5, h: 9 },
    { p: "main", dx: 1.2, dy: 0.0, w: 12, h: 8 },
    { p: "dag", dx: 0, dy: 0.2, w: 11.5, h: 7 },
    { p: "wt", dx: 1.0, dy: 1.6, w: 15, h: 10 },
    { p: "gates", dx: 0.4, dy: 0.2, w: 15.5, h: 9.5 },
    { p: "ver", dx: 0.8, dy: 0.4, w: 12.5, h: 8 },
    { p: "valve", dx: 0.6, dy: 0.3, w: 12.5, h: 9 },
    { p: "lab", dx: 0.6, dy: 0.2, w: 14, h: 8.5 },
    { p: "prov", dx: 0.2, dy: -1.4, w: 16, h: 10 },
    { p: "asm", dx: 0.8, dy: 0, w: 27, h: 23 },
];
export function createScene(canvas, overlay, t0, reduced) {
    let t = t0;
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);
    const scene = new THREE.Scene();
    const cam = new THREE.OrthographicCamera(-5, 5, 5, -5, -300, 600);
    const DIR = new THREE.Vector3(1, 1, 1).normalize();
    const geos = [];
    const mats = [];
    const parts = {};
    const order = [];
    const occ = new THREE.MeshBasicMaterial({
        colorWrite: false,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
    });
    mats.push(occ);
    const V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
    function mkPart(id, appear, focus, ex, as) {
        const group = new THREE.Group();
        const f = new THREE.Group();
        f.rotation.y = Math.PI / 4;
        group.add(f);
        scene.add(group);
        const p = { id, group, f, ex, as, appear, focus, mats: [], labs: [], alpha: 0 };
        parts[id] = p;
        order.push(p);
        return p;
    }
    function mat(p, kind) {
        let base = 1;
        const o = { color: INK, linewidth: LW };
        switch (kind) {
            case "ink": break;
            case "dim":
                o.color = DIM;
                base = 0.8;
                break;
            case "acc":
            case "accl":
                o.color = ACC;
                break;
            case "lead":
                o.color = DIM;
                o.depthTest = false;
                base = 0.85;
                break;
            case "dash":
                o.color = DIM;
                o.dashed = true;
                o.dashSize = 0.18;
                o.gapSize = 0.12;
                o.linewidth = LW * 0.85;
                base = 0.9;
                break;
            default:
                o.color = DIM;
                o.dashed = true;
                o.dashSize = 0.1;
                o.gapSize = 0.08;
                o.linewidth = LW * 0.7;
                o.depthFunc = THREE.GreaterDepth;
                base = 0.6;
        }
        const m = new LineMaterial(o);
        m.transparent = true;
        m.depthWrite = false;
        p.mats.push({ m, base, lead: kind === "lead" || kind === "accl" });
        mats.push(m);
        return m;
    }
    function seg(p, obj, pts, kind) {
        if (!pts.length)
            return;
        const g = new LineSegmentsGeometry();
        g.setPositions(pts);
        geos.push(g);
        const ls = new LineSegments2(g, mat(p, kind));
        if (kind === "dash" || kind === "hid")
            ls.computeLineDistances();
        obj.add(ls);
    }
    function strip(p, obj, pts, kind, closed = false) {
        const out = [];
        const n = pts.length / 3;
        for (let i = 0; i < n - 1 + (closed ? 1 : 0); i++) {
            const a = i * 3, b = ((i + 1) % n) * 3;
            out.push(pts[a], pts[a + 1], pts[a + 2], pts[b], pts[b + 1], pts[b + 2]);
        }
        seg(p, obj, out, kind);
    }
    function occluder(obj, g) {
        const m = new THREE.Mesh(g, occ);
        m.renderOrder = -1;
        geos.push(g);
        obj.add(m);
    }
    function box(p, obj, w, h, d, cx = 0, cy = 0, cz = 0, kind = "ink", solid = true) {
        const g = new THREE.BoxGeometry(w, h, d);
        g.translate(cx, cy, cz);
        if (solid)
            occluder(obj, g);
        const e = new THREE.EdgesGeometry(g);
        const arr = Array.from(e.attributes.position.array);
        e.dispose();
        seg(p, obj, arr, kind);
        if (solid)
            seg(p, obj, arr, "hid");
    }
    function ringPts(cx, cy, cz, r, n, out) {
        for (let i = 0; i < n; i++) {
            const a0 = (i / n) * Math.PI * 2, a1 = ((i + 1) / n) * Math.PI * 2;
            out.push(cx + r * Math.sin(a0), cy, cz + r * Math.cos(a0), cx + r * Math.sin(a1), cy, cz + r * Math.cos(a1));
        }
    }
    function cyl(p, obj, r, h, cx = 0, cy = 0, cz = 0, n = 32, all = false, kind = "ink") {
        const g = new THREE.CylinderGeometry(r, r, h, n);
        g.translate(cx, cy, cz);
        occluder(obj, g);
        const pts = [];
        ringPts(cx, cy + h / 2, cz, r, n, pts);
        ringPts(cx, cy - h / 2, cz, r, n, pts);
        if (all) {
            for (let i = 0; i < n; i++) {
                const a = (i / n) * Math.PI * 2;
                const x = cx + r * Math.sin(a), z = cz + r * Math.cos(a);
                pts.push(x, cy - h / 2, z, x, cy + h / 2, z);
            }
        }
        else {
            for (const sgn of [1, -1]) {
                const x = cx + sgn * r * R2, z = cz - sgn * r * R2;
                pts.push(x, cy - h / 2, z, x, cy + h / 2, z);
            }
        }
        seg(p, obj, pts, kind);
        seg(p, obj, pts, "hid");
    }
    function hatch(p, obj, o, u, v, W, H, step, kind) {
        const pts = [];
        for (let c = step; c < W + H; c += step) {
            const x0 = Math.max(0, c - H), x1 = Math.min(W, c);
            pts.push(o.x + u.x * x0 + v.x * (c - x0), o.y + u.y * x0 + v.y * (c - x0), o.z + u.z * x0 + v.z * (c - x0), o.x + u.x * x1 + v.x * (c - x1), o.y + u.y * x1 + v.y * (c - x1), o.z + u.z * x1 + v.z * (c - x1));
        }
        seg(p, obj, pts, kind);
    }
    // ---- 2D helpers in the facing plane ------------------------------------
    function line2(p, pts2, kind, g = p.f) {
        const out = [];
        for (let i = 0; i < pts2.length; i += 2)
            out.push(pts2[i], pts2[i + 1], 0);
        seg(p, g, out, kind);
    }
    function rect2(p, x, y, w, h, kind, g = p.f) {
        line2(p, [x, y, x + w, y, x + w, y, x + w, y + h, x + w, y + h, x, y + h, x, y + h, x, y], kind, g);
    }
    function arrow2(p, x1, y1, x2, y2, kind, head = 0.22, g = p.f) {
        const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1;
        const ux = dx / L, uy = dy / L, nx = -uy, ny = ux;
        line2(p, [
            x1, y1, x2, y2,
            x2, y2, x2 - ux * head + nx * head * 0.4, y2 - uy * head + ny * head * 0.4,
            x2, y2, x2 - ux * head - nx * head * 0.4, y2 - uy * head - ny * head * 0.4,
        ], kind, g);
    }
    function ring2(p, cx, cy, r, kind, g = p.f) {
        const pts = [];
        const n = 20;
        for (let i = 0; i < n; i++) {
            const a0 = (i / n) * Math.PI * 2, a1 = ((i + 1) / n) * Math.PI * 2;
            pts.push(cx + r * Math.cos(a0), cy + r * Math.sin(a0), cx + r * Math.cos(a1), cy + r * Math.sin(a1));
        }
        line2(p, pts, kind, g);
    }
    function cloud2(p, cx, cy, w, h, kind) {
        const per = 2 * (w + h);
        const bumps = Math.round(per / 0.55);
        const amp = 0.17;
        const pts = [];
        const N = bumps * 8;
        for (let i = 0; i <= N; i++) {
            const u = (i / N) * per;
            const k = (i / N) * bumps;
            const b = amp * Math.sqrt(Math.max(0, 1 - Math.pow(2 * (k - Math.floor(k)) - 1, 2)));
            let x, y, nx, ny;
            if (u < w) {
                x = -w / 2 + u;
                y = -h / 2;
                nx = 0;
                ny = -1;
            }
            else if (u < w + h) {
                x = w / 2;
                y = -h / 2 + (u - w);
                nx = 1;
                ny = 0;
            }
            else if (u < 2 * w + h) {
                x = w / 2 - (u - w - h);
                y = h / 2;
                nx = 0;
                ny = 1;
            }
            else {
                x = -w / 2;
                y = h / 2 - (u - 2 * w - h);
                nx = -1;
                ny = 0;
            }
            pts.push(cx + x + nx * b, cy + y + ny * b, 0);
        }
        strip(p, p.f, pts, kind);
    }
    // dimension line with arrowheads between two 2D points, offset sideways by `off`
    function dim2(p, x1, y1, x2, y2, off, key, align) {
        const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1;
        const nx = -dy / L, ny = dx / L;
        const ax = x1 + nx * off, ay = y1 + ny * off, bx = x2 + nx * off, by = y2 + ny * off;
        const o = Math.sign(off) * 0.18;
        line2(p, [x1, y1, ax + nx * o, ay + ny * o, x2, y2, bx + nx * o, by + ny * o], "lead");
        arrow2(p, (ax + bx) / 2, (ay + by) / 2, ax, ay, "lead", 0.26);
        arrow2(p, (ax + bx) / 2, (ay + by) / 2, bx, by, "lead", 0.26);
        label(p, p.f, key, (ax + bx) / 2 + nx * Math.sign(off) * 0.05, (ay + by) / 2, { align, tone: "ink" });
    }
    function label(p, obj, key, x, y, o = {}) {
        const el = document.createElement("div");
        const align = o.align ?? "l";
        el.className = `lab lab-${align}` + (o.tone === "acc" ? " lab-acc" : "") + (o.sec ? " sec" : "");
        if (o.num) {
            const b = document.createElement("span");
            b.className = "bub";
            b.textContent = o.num;
            el.appendChild(b);
        }
        const col = document.createElement("span");
        col.className = "col";
        const textEl = document.createElement("span");
        textEl.className = "lt";
        col.appendChild(textEl);
        let subEl = null;
        if (o.sub) {
            subEl = document.createElement("span");
            subEl.className = "ls";
            col.appendChild(subEl);
        }
        el.appendChild(col);
        overlay.appendChild(el);
        p.labs.push({
            el, obj, p: V(x, y, 0), kind: o.kind ?? (o.num ? "num" : "note"), key, sub: o.sub, num: o.num,
            align, tone: o.tone ?? "ink", textEl, subEl,
        });
    }
    /** leader from (px,py) to (qx,qy) with a label at q */
    function callout(p, key, px, py, qx, qy, o = {}) {
        line2(p, [px, py, qx, qy], "lead");
        ring2(p, px, py, 0.07, "lead");
        label(p, p.f, key, qx, qy, o);
    }
    // =========================================================================
    //  PARTS
    // =========================================================================
    const ZERO = V(0, 0, 0);
    const EX = {
        repo: V(0, 0, 0), valve: V(0, 5.0, 0), ver: V(0, 10.0, 0), gates: V(0, 15.4, 0),
        wt: V(0, 21.4, 0), dag: V(0, 27.6, 0), main: V(0, 33.2, 0), lab: V(13, 16.4, -1), prov: V(0, -5.6, 0),
    };
    const AS = {
        repo: V(0, 0, 0), valve: V(0, 2.9, 0), ver: V(0, 5.0, 0), gates: V(0, 7.3, 0),
        wt: V(0, 10.1, 0), dag: V(0, 12.5, 0), main: V(0, 14.8, 0), lab: V(9.2, 8.3, 0), prov: V(0, -3.0, 0),
    };
    // 0 REPO + scribbles -------------------------------------------------------
    const repo = mkPart("repo", 0, 0, EX.repo, AS.repo);
    box(repo, repo.group, 4.2, 2.2, 4.2);
    {
        const ex = 0.012;
        // seal: strap lines around the box
        seg(repo, repo.group, [
            -2.1, 0.55, 2.1 + ex, 2.1, 0.55, 2.1 + ex,
            2.1 + ex, 0.55, 2.1, 2.1 + ex, 0.55, -2.1,
            2.1, 0.45, 2.1 + ex, 2.1, 0.45, 2.1 + ex,
        ], "dim");
        hatch(repo, repo.group, V(-2.1, 1.1 + ex, -2.1), V(1, 0, 0), V(0, 0, 1), 4.2, 4.2, 0.45, "dim");
    }
    callout(repo, "c.repo", 2.7, 0.2, 3.6, 1.9, { num: "01", align: "l" });
    const scr = mkPart("scr", 0, 0, ZERO, ZERO);
    {
        let seed = 11;
        const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
        for (let k = 0; k < 4; k++) {
            const ctrl = [];
            let th = rnd() * 6.28, ph = (rnd() - 0.5) * 1.6;
            for (let i = 0; i < 26; i++) {
                th += 0.5 + rnd() * 0.9;
                ph += (rnd() - 0.5) * 1.3;
                ph = Math.max(-1.0, Math.min(1.0, ph));
                const rr = 1.02 + 0.18 * Math.sin(i * 1.3 + k) + rnd() * 0.1;
                ctrl.push(V(3.0 * rr * Math.cos(th) * Math.cos(ph), 1.2 * rr * Math.sin(ph) + 0.2, 3.0 * rr * Math.sin(th) * Math.cos(ph)));
            }
            const pts = [];
            for (const q of new THREE.CatmullRomCurve3(ctrl, false, "catmullrom", 0.5).getPoints(260))
                pts.push(q.x, q.y, q.z);
            strip(scr, scr.group, pts, k % 2 === 0 ? "ink" : "dim");
        }
    }
    label(repo, repo.f, "c.copy", -3.6, 2.8, { align: "r", kind: "note" });
    label(repo, repo.f, "c.reprompt", -3.9, -0.1, { align: "r", kind: "note" });
    label(repo, repo.f, "c.burn", -3.3, -2.5, { align: "r", kind: "note" });
    line2(repo, [-3.5, 2.55, -2.3, 1.7, -3.7, -0.1, -2.5, 0.0, -3.1, -2.3, -2.2, -1.4], "lead");
    // 1 MAIN AGENT -------------------------------------------------------------
    const main = mkPart("main", 1, 1, EX.main, AS.main);
    cyl(main, main.group, 1.3, 1.5, 0, 0, 0, 8, true);
    box(main, main.group, 0.9, 0.9, 0.9, 3.0, -0.3, -3.0);
    arrow2(main, 3.5, -0.6, 1.9, -0.6, "dash", 0.2); // you -> main, in facing plane
    seg(main, main.group, [0, -0.75, 0, 0, -2.0, 0], "dash");
    line2(main, [-0.35, -2.25, 0.35, -2.55, -0.35, -2.55, 0.35, -2.25], "acc");
    callout(main, "c.main", 1.0, 0.9, 1.8, 2.5, { num: "02", sub: "c.main2", align: "l" });
    callout(main, "c.you", 4.2, 0.1, 4.8, 1.2, { align: "l" });
    callout(main, "c.nowrite", 0.4, -2.4, 1.6, -3.1, { align: "l", tone: "acc" });
    // 2 PLANNER DAG ------------------------------------------------------------
    const dag = mkPart("dag", 2, 2, EX.dag, AS.dag);
    {
        const N = [[-3.4, 0], [-1.2, 1.1], [-1.2, -1.1], [1.1, 1.7], [1.1, 0.2], [1.1, -1.5], [3.4, 0.2]];
        const E = [[0, 1], [0, 2], [1, 3], [1, 4], [2, 5], [3, 6], [4, 6], [5, 6]];
        const s = 0.32;
        for (const [x, y] of N) {
            rect2(dag, x - s, y - s, 2 * s, 2 * s, "ink");
        }
        for (const [a, b] of E) {
            const A = N[a], B = N[b];
            const dx = B[0] - A[0], dy = B[1] - A[1], L = Math.hypot(dx, dy);
            const ux = dx / L, uy = dy / L;
            const k = Math.abs(ux) > Math.abs(uy) ? s / Math.abs(ux) : s / Math.abs(uy);
            arrow2(dag, A[0] + ux * k, A[1] + uy * k, B[0] - ux * (k + 0.02), B[1] - uy * (k + 0.02), "dim", 0.2);
        }
        rect2(dag, -4.2, -2.4, 8.4, 4.8, "dash");
        const j = N[6];
        rect2(dag, j[0] - 0.5, j[1] - 0.5, 1, 1, "dash");
    }
    callout(dag, "c.dag", -3.4, 0.4, -4.4, 3.0, { num: "03", align: "l" });
    callout(dag, "c.par", 1.1, 1.7, 2.6, 3.0, { align: "l" });
    callout(dag, "c.join", 3.4, -0.4, 4.2, -2.9, { align: "r", sec: true });
    callout(dag, "c.plan", -3.4, -0.4, -4.4, -2.9, { align: "l", tone: "acc" });
    // 3 WORKTREES --------------------------------------------------------------
    const wt = mkPart("wt", 3, 3, EX.wt, AS.wt);
    {
        for (const x of [-3.0, 0, 3.0]) {
            const g = new THREE.BoxGeometry(2.2, 1.9, 2.2);
            g.translate(x, 0, 0);
            const e = new THREE.EdgesGeometry(g);
            seg(wt, wt.group, Array.from(e.attributes.position.array), "dash");
            e.dispose();
            g.dispose();
            box(wt, wt.group, 0.8, 0.8, 0.8, x, -0.2, 0);
        }
        // the outside: target repo marker as a thin sealed slab beneath
        box(wt, wt.group, 8.6, 0.14, 3.0, 0, -1.5, 0, "dim", false);
    }
    callout(wt, "c.wt", -3.0, 1.0, -4.2, 3.0, { num: "04", align: "l", sub: "c.wt2" });
    callout(wt, "c.wtpath", 0.8, 1.4, 1.4, 3.3, { align: "l", sec: true });
    callout(wt, "c.slice", 3.0, 0.2, 4.6, 1.5, { align: "l", sec: true });
    callout(wt, "c.out", 2.0, -2.0, 3.6, -3.0, { align: "l", tone: "acc", sec: true });
    // 4 GATES ------------------------------------------------------------------
    const gates = mkPart("gates", 4, 4, EX.gates, AS.gates);
    {
        const rr = [1.35, 1.1, 0.85, 0.6]; // precheck on top, widest opening
        for (let i = 0; i < 4; i++) {
            const y = (1.5 - i) * 0.85;
            box(gates, gates.group, 3.6, 0.22, 3.6, 0, y, 0);
            const pts = [];
            ringPts(0, y + 0.113, 0, rr[i], 28, pts);
            seg(gates, gates.group, pts, "ink");
        }
        seg(gates, gates.group, [0, -2.2, 0, 0, 2.2, 0], "dash");
    }
    callout(gates, "c.g1", -2.4, 0.92, -3.2, 0.92, { align: "r" });
    callout(gates, "c.g2", -2.4, 0.22, -3.2, 0.22, { align: "r" });
    callout(gates, "c.g3", -2.4, -0.48, -3.2, -0.48, { align: "r" });
    callout(gates, "c.g4", -2.4, -1.18, -3.2, -1.18, { align: "r" });
    callout(gates, "c.gates", -2.0, 2.0, -4.4, 3.4, { num: "05", align: "r" });
    // plate order top->bottom is flow: precheck on top. fix mapping by swapping labels below
    cloud2(gates, 4.9, 3.0, 4.3, 1.2, "accl");
    label(gates, gates.f, "c.cloud", 4.9, 3.0, { align: "c", tone: "acc" });
    line2(gates, [3.6, 2.4, 2.4, 1.0], "lead");
    dim2(gates, 3.2, -1.2, 3.2, 1.2, 0.6, "c.dim4", "l");
    label(gates, gates.f, "c.llm", 0.8, -3.0, { align: "l", sec: true });
    arrow2(gates, 0.6, -2.0, 0.6, -2.9, "ink", 0.22);
    // 5 VERIFIER ---------------------------------------------------------------
    const ver = mkPart("ver", 5, 5, EX.ver, AS.ver);
    {
        const w = 2.8, h = 1.3, d = 2.8, e = 0.012;
        box(ver, ver.group, w, h, d);
        hatch(ver, ver.group, V(-w / 2, h / 2 + e, -d / 2), V(1, 0, 0), V(0, 0, 1), w, d, 0.22, "ink");
        hatch(ver, ver.group, V(w / 2 + e, -h / 2, -d / 2), V(0, 0, 1), V(0, 1, 0), d, h, 0.22, "dim");
        hatch(ver, ver.group, V(-w / 2, -h / 2, d / 2 + e), V(1, 0, 0), V(0, 1, 0), w, h, 0.22, "dim");
    }
    callout(ver, "c.ver", 1.9, 0.5, 3.2, 2.2, { num: "06", align: "l" });
    callout(ver, "c.fam", 2.0, -0.2, 3.6, 0.9, { align: "l", sec: true });
    callout(ver, "c.ro", 1.6, -0.9, 3.2, -0.3, { align: "l" });
    callout(ver, "c.fresh", -1.2, 1.1, -3.0, 2.2, { align: "r" });
    // 6 MERGE VALVE ------------------------------------------------------------
    const valve = mkPart("valve", 6, 6, EX.valve, AS.valve);
    {
        cyl(valve, valve.group, 0.42, 3.0, 0, 0, 0, 24);
        cyl(valve, valve.group, 0.75, 0.12, 0, -1.35, 0, 24);
        cyl(valve, valve.group, 0.75, 0.12, 0, 1.35, 0, 24);
        box(valve, valve.group, 1.5, 1.1, 1.5, 0, 0, 0);
        seg(valve, valve.group, [0, 0.55, 0, 0, 1.15, 0], "acc");
        const wheel = new THREE.Group();
        wheel.position.y = 1.2;
        valve.group.add(wheel);
        const pts = [];
        ringPts(0, 0, 0, 0.8, 32, pts);
        ringPts(0, 0, 0, 0.66, 32, pts);
        for (let i = 0; i < 4; i++) {
            const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
            pts.push(0, 0, 0, 0.66 * Math.sin(a), 0, 0.66 * Math.cos(a));
        }
        seg(valve, wheel, pts, "acc");
        valve.group.userData.wheel = wheel;
    }
    callout(valve, "c.valve", 0.85, 0.1, 2.4, 2.0, { num: "07", align: "l" });
    callout(valve, "c.human", 1.0, 1.2, 2.7, 3.0, { align: "l", tone: "acc" });
    callout(valve, "c.card", -0.9, 0.9, -2.4, 2.3, { align: "r" });
    callout(valve, "c.zero", -0.9, -1.0, -2.4, -2.2, { align: "r", tone: "acc" });
    // 7 LAB LEDGER -------------------------------------------------------------
    const lab = mkPart("lab", 7, 7, EX.lab, AS.lab);
    {
        // drum (SQLite) at screen-left of the part origin: world offset along -R
        const dx = -2.4;
        cyl(lab, lab.group, 1.0, 1.7, dx * R2, 0, -dx * R2, 28);
        const pts = [];
        ringPts(dx * R2, 0, -dx * R2, 1.0, 28, pts);
        seg(lab, lab.group, pts, "dim");
        // shadow A/B: two small tiles, dashed link to drum
        rect2(lab, -3.7, 1.6, 0.7, 0.7, "ink");
        rect2(lab, -3.7, 0.7, 0.7, 0.7, "ink");
        line2(lab, [-3.35, 1.6, -3.35, 1.4, -3.35, 0.7, -3.35, 0.5], "dim");
        // diff page
        rect2(lab, 1.2, -1.4, 2.3, 2.9, "ink");
        for (let i = 0; i < 6; i++) {
            const y = 1.1 - i * 0.42;
            line2(lab, [1.45, y, 1.45 + (i % 3 === 0 ? 1.4 : 1.9), y], i === 1 || i === 4 ? "acc" : "dim");
        }
        arrow2(lab, -1.1, 0.1, 1.1, 0.1, "dash", 0.24);
        // approval tick
        line2(lab, [3.9, -0.2, 4.15, -0.5, 4.15, -0.5, 4.7, 0.3], "acc");
        seg(lab, lab.group, [-0.5, 0, 0.5, -0.5, 0, 0.5], "hid");
    }
    callout(lab, "c.lab", -2.0, 1.1, -3.4, 3.2, { num: "08", align: "r" });
    callout(lab, "c.sql", -2.2, -0.9, -3.9, -2.2, { align: "r" });
    callout(lab, "c.shadow", -3.0, 1.95, -4.9, 1.2, { align: "r" });
    callout(lab, "c.diff", 2.4, 1.5, 3.0, 2.8, { align: "l" });
    callout(lab, "c.appr", 4.4, -0.1, 4.6, -1.4, { align: "l", tone: "acc" });
    callout(lab, "c.adv", 2.4, -1.4, 1.8, -2.6, { align: "l" });
    // 8 PROVIDER BUS -----------------------------------------------------------
    const prov = mkPart("prov", 8, 8, EX.prov, AS.prov);
    {
        box(prov, prov.group, 9.4, 0.5, 0.8, 0, 0, 0);
        const xs = [-3.3, -1.1, 1.1, 3.3];
        for (const x of xs) {
            cyl(prov, prov.group, 0.38, 0.7, x, 0.6, 0, 20);
            const pts = [];
            ringPts(x, 0.98, 0, 0.22, 16, pts);
            seg(prov, prov.group, pts, "dim");
        }
        const g = new THREE.BoxGeometry(10.4, 1.7, 1.8);
        g.translate(0, 0.35, 0);
        const e = new THREE.EdgesGeometry(g);
        seg(prov, prov.group, Array.from(e.attributes.position.array), "dash");
        e.dispose();
        g.dispose();
    }
    {
        const keys = ["c.p1", "c.p2", "c.p3", "c.p4"];
        const xs = [-3.3, -1.1, 1.1, 3.3];
        for (let i = 0; i < 4; i++) {
            const sx = xs[i] * R2;
            const sy = 0.98 * 0.816 - xs[i] * 0.408 * 1;
            callout(prov, keys[i], sx, sy - 0.2, sx, -2.6 - i * 0.62, { align: "r", num: i === 0 ? "09" : undefined, kind: i === 0 ? "num" : "note" });
        }
        callout(prov, "c.bus", -3.3, 2.0, -4.6, 3.2, { align: "r", sub: "c.loop", kind: "note" });
        callout(prov, "c.keys", 4.4, -1.0, 4.6, 0.2, { align: "l", tone: "acc" });
    }
    // riser from the bus up to the roles (dashed), vertices updated per frame
    const riser = mkPart("riser", 8, -1, ZERO, ZERO);
    const riserPos = new Float32Array(6 * 2 * 3);
    const riserGeo = new LineSegmentsGeometry();
    riserGeo.setPositions(riserPos);
    geos.push(riserGeo);
    const riserLine = new LineSegments2(riserGeo, mat(riser, "dash"));
    riserLine.frustumCulled = false;
    riser.group.add(riserLine);
    const RX = -5.4;
    const riserTargets = [];
    // 9 ASSEMBLY ANNOTATIONS ---------------------------------------------------
    const asm = mkPart("asm", 9, 9, AS.repo, AS.repo);
    {
        // chain line (long dash) of the cut plane, in the facing plane at origin
        const top = 17.2, bot = -4.6;
        line2(asm, [0, bot, 0, top], "dash");
        // arrows at both ends
        line2(asm, [-0.8, top, 0.8, top, -0.8, bot, 0.8, bot], "ink");
        arrow2(asm, 0.8, top, 0.8, top + 1.1, "ink", 0.3);
        arrow2(asm, 0.8, bot, 0.8, bot + 0 - 1.1, "ink", 0.3);
    }
    label(asm, asm.f, "c.a", 1.5, 18.3, { align: "l", kind: "note" });
    label(asm, asm.f, "c.a", 1.5, -5.6, { align: "l", kind: "note" });
    label(asm, asm.f, "c.sec", -1.5, 18.3, { align: "r", kind: "note", tone: "acc" });
    asm.alpha = 0;
    // =========================================================================
    //  numbered bubbles stay; everything else per-frame
    // =========================================================================
    riserTargets.push(parts.dag, parts.wt, parts.ver, parts.main);
    scene.updateMatrixWorld(true);
    const tmp = V();
    const camTarget = V();
    const camA = V();
    const camB = V();
    let W = 1, H = 1;
    let asp = 1;
    let langDirty = true;
    const dirOffset = V();
    dirOffset.copy(DIR).multiplyScalar(120);
    function camPoint(c, out, asmW) {
        if (c.p === "asm") {
            out.set(AS.gates.x + 1.2, AS.gates.y - 3.6, 0);
            return;
        }
        const part = parts[c.p];
        out.copy(part.ex);
        if (c.p === "prov")
            out.copy(part.ex);
        const dx = c.dx - (W < 600 && c.p === "lab" ? 1.8 : 0);
        out.x += dx * R2;
        out.z -= dx * R2;
        out.y += c.dy;
        void asmW;
    }
    function applyLang() {
        for (const p of order) {
            for (const l of p.labs) {
                l.textEl.textContent = t(l.key);
                if (l.subEl && l.sub)
                    l.subEl.textContent = t(l.sub);
                else if (l.subEl)
                    l.subEl.textContent = "";
            }
        }
        langDirty = false;
        for (const p of order)
            for (const l of p.labs)
                l.w = undefined;
    }
    function render(sRaw) {
        if (langDirty)
            applyLang();
        const Es = shape(sRaw);
        const asmW = smooth(0, 1, clamp01(Es - 8));
        // camera
        const i0 = Math.min(CAMS.length - 2, Math.max(0, Math.floor(Es)));
        const f = clamp01(Es - i0);
        const c0 = CAMS[i0], c1 = CAMS[i0 + 1];
        // exploded positions are used for camera points up to sheet 8; for sheet 9 the assembly centre
        camPoint(c0, camA, 0);
        camPoint(c1, camB, 0);
        camTarget.lerpVectors(camA, camB, f);
        const w = lerp(c0.w, c1.w, f) * (W < 600 ? 1.2 : 1), hMin = lerp(c0.h, c1.h, f);
        const Hh = Math.max(w / asp, hMin * (W < 600 ? 1.1 : 1));
        cam.left = (-Hh * asp) / 2;
        cam.right = (Hh * asp) / 2;
        cam.top = Hh / 2;
        cam.bottom = -Hh / 2;
        cam.updateProjectionMatrix();
        cam.position.copy(camTarget).add(dirOffset);
        cam.lookAt(camTarget);
        cam.updateMatrixWorld();
        // parts
        for (const p of order) {
            const appearT = p.appear === 0 ? 1 : smooth(0, 1, clamp01(Es - (p.appear - 1)));
            let focusW;
            if (p.focus < 0)
                focusW = 1;
            else
                focusW = 1 - Math.min(1, Math.abs(Es - p.focus));
            focusW = Math.max(focusW, asmW);
            const dimLvl = p.focus < 0 ? 0.3 : lerp(0.26, 0.06, smooth(1, 2.2, Math.abs(Es - p.focus)));
            let a = appearT * lerp(dimLvl, 1, focusW);
            if (p.id === "scr") {
                const q = clamp01(Es);
                a = 1 - smooth(0, 0.7, q);
                p.group.scale.setScalar(1 + q * 0.5);
                p.group.position.set(0, 0, 0);
            }
            else if (p.id === "asm") {
                a = asmW;
                p.group.position.set(0, 0, 0);
            }
            else if (p.id === "riser") {
                a = appearT * lerp(0.0, 0.7, clamp01(Es - 7.4)) * 1;
            }
            else {
                // lift-off from the repo, then collapse into assembly
                p.group.position.lerpVectors(p.ex, p.as, asmW).multiplyScalar(appearT);
            }
            p.alpha = a;
            p.group.visible = a > 0.01;
            const lw = p.focus < 0 ? 1 : smooth(0.35, 0.95, focusW) * (1 - asmW);
            for (const m of p.mats)
                m.m.opacity = m.base * a * (m.lead ? lw : 1);
        }
        const wheel = parts.valve.group.userData.wheel;
        wheel.rotation.y = Es * 0.9;
        // riser vertices
        {
            const bus = parts.prov.group.position;
            const r = riserPos;
            let n = 0;
            let topY = bus.y;
            riserTargets.forEach((tp) => { topY = Math.max(topY, tp.group.position.y); });
            r[n++] = RX;
            r[n++] = bus.y;
            r[n++] = 0;
            r[n++] = RX;
            r[n++] = topY;
            r[n++] = 0;
            for (const tp of riserTargets) {
                const y = tp.group.position.y;
                r[n++] = RX;
                r[n++] = y;
                r[n++] = 0;
                r[n++] = -2.1;
                r[n++] = y;
                r[n++] = 0;
            }
            r[n++] = RX;
            r[n++] = bus.y;
            r[n++] = 0;
            r[n++] = -4.7;
            r[n++] = bus.y;
            r[n++] = 0;
            // write straight into the instanced interleaved buffer (no per-frame allocation)
            const ib = riserGeo.attributes.instanceStart.data;
            ib.array.set(r);
            ib.needsUpdate = true;
            riserLine.computeLineDistances();
        }
        scene.updateMatrixWorld(true);
        // labels
        for (const p of order) {
            const focusW = p.focus < 0 ? 0 : Math.max(1 - Math.min(1, Math.abs(Es - p.focus)), asmW);
            for (const l of p.labs) {
                let o;
                const full = smooth(0.3, 0.8, focusW) * (1 - (p.id === "asm" ? 0 : 0));
                if (p.id === "asm")
                    o = p.alpha;
                else if (l.kind === "num")
                    o = p.alpha * (asmW > 0.5 ? 1 : 1);
                else
                    o = p.alpha * full * (1 - asmW);
                const mini = l.kind === "num" && (asmW > 0.5 || focusW < 0.55);
                if (mini !== l.mini) {
                    l.mini = mini;
                    l.el.classList.toggle("mini", mini);
                }
                if (o < 0.02 || !p.group.visible) {
                    if (l.el.style.opacity !== "0") {
                        l.el.style.opacity = "0";
                        l.el.style.visibility = "hidden";
                    }
                    continue;
                }
                tmp.copy(l.p);
                l.obj.localToWorld(tmp);
                tmp.project(cam);
                let px = (tmp.x * 0.5 + 0.5) * W;
                let py = (1 - (tmp.y * 0.5 + 0.5)) * H;
                l.el.style.visibility = "visible";
                if (W < 700) {
                    // narrow stage: keep the label text inside the band instead of cropping it at the edge
                    const w = l.w ?? (l.w = l.el.offsetWidth);
                    const [a, b] = l.align === "l" ? [6, 6 + w] : l.align === "r" ? [-6 - w, -6] : [-w / 2, w / 2];
                    px = Math.min(Math.max(px, 4 - a), W - 4 - b);
                    py = Math.min(Math.max(py, 14), H - 12);
                }
                l.el.style.opacity = o.toFixed(2);
                l.el.style.transform = `translate3d(${px.toFixed(1)}px,${py.toFixed(1)}px,0)`;
            }
        }
        renderer.render(scene, cam);
    }
    function resize(w, h) {
        W = Math.max(1, w);
        H = Math.max(1, h);
        for (const p of order)
            for (const l of p.labs)
                l.w = undefined;
        asp = W / H;
        renderer.setSize(W, H, false);
        for (const m of mats)
            if (m instanceof LineMaterial)
                m.resolution.set(W, H);
    }
    function dispose() {
        for (const g of geos)
            g.dispose();
        for (const m of mats)
            m.dispose();
        renderer.dispose();
        renderer.forceContextLoss();
    }
    void reduced;
    return {
        setLang(fn) { t = fn; langDirty = true; },
        resize,
        render,
        dispose,
    };
}
