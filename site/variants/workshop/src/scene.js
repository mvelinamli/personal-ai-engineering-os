import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
/* ------------------------------------------------------------------ */
/* constants                                                            */
/* ------------------------------------------------------------------ */
const N = 10; // stations
const SP = 18; // spacing along x
const BELT_Y = 0.62;
const FONT_C = '"Avenir Next Condensed","Arial Narrow","Helvetica Neue",Arial,sans-serif';
const FONT_M = 'ui-monospace,"SF Mono",Menlo,Consolas,monospace';
const COL = {
    putty: 0xd9cdb1,
    cream: 0xf3ecda,
    paper: 0xf7f2e6,
    orange: 0xe4571b,
    green: 0x2f6b4f,
    graphite: 0x2c2c2a,
    steel: 0x4a4a46,
    ochre: 0xdba11d,
    brown: 0xb08653,
    red: 0xc23a22,
    grey: 0x9a9486,
    wall: 0xe4dac0,
    desk: 0xc79d6a,
};
/* ------------------------------------------------------------------ */
/* helpers                                                              */
/* ------------------------------------------------------------------ */
function rng(seed) {
    let a = seed >>> 0;
    return () => {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const smooth = (a, b, x) => {
    const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
    return t * t * (3 - 2 * t);
};
const clamp01 = (x) => Math.min(1, Math.max(0, x));
const lerp = (a, b, t) => a + (b - a) * t;
const mat = (color, rough = 0.88) => new THREE.MeshStandardMaterial({ color, roughness: rough, metalness: 0 });
/* ------------------------------------------------------------------ */
/* scene                                                                */
/* ------------------------------------------------------------------ */
export function createScene(canvas, reduced) {
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "default" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.NeutralToneMapping;
    renderer.toneMappingExposure = 1.0;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(COL.wall);
    scene.fog = new THREE.Fog(COL.wall, 38, 95);
    const camera = new THREE.PerspectiveCamera(36, 1, 0.5, 200);
    const hemi = new THREE.HemisphereLight(0xfff4e0, 0xb9a98a, 1.25);
    scene.add(hemi);
    const sun = new THREE.DirectionalLight(0xfff0d6, 2.6);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    sun.shadow.camera.left = -17;
    sun.shadow.camera.right = 17;
    sun.shadow.camera.top = 13;
    sun.shadow.camera.bottom = -13;
    sun.shadow.camera.near = 1;
    sun.shadow.camera.far = 60;
    sun.shadow.bias = -0.0004;
    sun.shadow.normalBias = 0.03;
    scene.add(sun, sun.target);
    let lang = "en";
    const labels = [];
    /* ---------- builders ---------- */
    const M = {
        putty: mat(COL.putty),
        cream: mat(COL.cream),
        paper: mat(COL.paper, 0.95),
        orange: mat(COL.orange),
        green: mat(COL.green),
        graphite: mat(COL.graphite, 0.7),
        steel: mat(COL.steel, 0.6),
        ochre: mat(COL.ochre),
        brown: mat(COL.brown),
        red: mat(COL.red),
        grey: mat(COL.grey),
        wall: mat(COL.wall, 1),
        desk: mat(COL.desk, 0.8),
        glass: new THREE.MeshStandardMaterial({
            color: 0xe9f3ee,
            roughness: 0.15,
            transparent: true,
            opacity: 0.2,
            depthWrite: false,
        }),
    };
    const rbCache = new Map();
    function rb(w, h, d, m, parent, x = 0, y = 0, z = 0, r = 0.09, shadow = true) {
        const rr = Math.min(r, Math.min(w, h, d) * 0.45);
        const key = `${w}|${h}|${d}|${rr}`;
        let g = rbCache.get(key);
        if (!g) {
            g = new RoundedBoxGeometry(w, h, d, 2, rr);
            rbCache.set(key, g);
        }
        const mesh = new THREE.Mesh(g, m);
        mesh.position.set(x, y, z);
        mesh.castShadow = shadow;
        mesh.receiveShadow = true;
        parent.add(mesh);
        return mesh;
    }
    function cyl(rt, rbm, h, m, parent, x = 0, y = 0, z = 0, seg = 20) {
        const mesh = new THREE.Mesh(new THREE.CylinderGeometry(rt, rbm, h, seg), m);
        mesh.position.set(x, y, z);
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        parent.add(mesh);
        return mesh;
    }
    function label(w, h, draw, parent, x = 0, y = 0, z = 0, res = 512) {
        const cv = document.createElement("canvas");
        cv.width = res;
        cv.height = Math.max(8, Math.round((res * h) / w));
        const tex = new THREE.CanvasTexture(cv);
        tex.colorSpace = THREE.SRGBColorSpace;
        tex.anisotropy = 4;
        const rec = { tex, cv, draw };
        labels.push(rec);
        paint(rec);
        const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshLambertMaterial({ map: tex, transparent: true }));
        m.position.set(x, y, z);
        m.receiveShadow = true;
        parent.add(m);
        return m;
    }
    function paint(rec) {
        const c = rec.cv.getContext("2d");
        if (!c)
            return;
        c.save();
        c.clearRect(0, 0, rec.cv.width, rec.cv.height);
        rec.draw(c, rec.cv.width, rec.cv.height, lang);
        c.restore();
        rec.tex.needsUpdate = true;
    }
    const tr = (l, en, t) => (l === "tr" ? t : en);
    function plate(c, w, h, bg, fg, text, opts = {}) {
        c.fillStyle = bg;
        c.fillRect(0, 0, w, h);
        if (opts.border) {
            c.strokeStyle = opts.border;
            c.lineWidth = Math.max(4, h * 0.05);
            c.strokeRect(c.lineWidth * 1.4, c.lineWidth * 1.4, w - c.lineWidth * 2.8, h - c.lineWidth * 2.8);
        }
        let size = h * (opts.scale ?? 0.56);
        const font = (s) => (opts.mono ? `700 ${s}px ${FONT_M}` : `800 ${s}px ${FONT_C}`);
        c.font = font(size);
        while (c.measureText(text).width > w * 0.88 && size > 8) {
            size -= 2;
            c.font = font(size);
        }
        c.fillStyle = fg;
        c.textBaseline = "middle";
        c.textAlign = opts.align === "left" ? "left" : "center";
        c.fillText(text, opts.align === "left" ? w * 0.06 : w / 2, h * 0.54);
    }
    function sign(parent, w, h, x, y, z, text, bg, fg, opts = {}) {
        const body = rb(w, h, 0.12, M.graphite, parent, x, y, z, 0.04);
        body.receiveShadow = true;
        label(w - 0.1, h - 0.1, (c, cw, ch, l) => plate(c, cw, ch, bg, fg, text(l), opts), parent, x, y, z + 0.07, Math.max(256, Math.round(w * 110)));
    }
    function makeBot(parent, bodyM, headM, s) {
        const g = new THREE.Group();
        g.scale.setScalar(s);
        rb(0.45, 0.7, 0.5, M.graphite, g, -0.38, 0.35, 0, 0.06);
        rb(0.45, 0.7, 0.5, M.graphite, g, 0.38, 0.35, 0, 0.06);
        rb(1.5, 1.5, 1.1, bodyM, g, 0, 1.45, 0, 0.18);
        rb(0.6, 0.45, 0.06, M.cream, g, 0, 1.55, 0.56, 0.02, false);
        const head = new THREE.Group();
        head.position.set(0, 2.2, 0);
        g.add(head);
        rb(1.25, 0.9, 1.0, headM, head, 0, 0.45, 0, 0.18);
        const eyeG = new THREE.CylinderGeometry(0.14, 0.14, 0.1, 14);
        for (const ex of [-0.27, 0.27]) {
            const e = new THREE.Mesh(eyeG, M.graphite);
            e.rotation.x = Math.PI / 2;
            e.position.set(ex, 0.5, 0.5);
            head.add(e);
        }
        cyl(0.04, 0.04, 0.5, M.graphite, head, 0.3, 1.15, 0, 8);
        const ball = new THREE.Mesh(new THREE.SphereGeometry(0.1, 10, 8), M.orange);
        ball.position.set(0.3, 1.43, 0);
        head.add(ball);
        const hat = new THREE.Mesh(new THREE.SphereGeometry(0.6, 16, 8, 0, Math.PI * 2, 0, Math.PI / 2), M.orange);
        hat.position.set(0, 0.88, 0);
        hat.castShadow = true;
        head.add(hat);
        cyl(0.72, 0.72, 0.07, M.orange, head, 0, 0.88, 0.08, 20);
        const arm = (sx) => {
            const a = new THREE.Group();
            a.position.set(sx * 0.95, 2.0, 0);
            rb(0.32, 1.0, 0.34, bodyM, a, 0, -0.45, 0, 0.1);
            g.add(a);
            return a;
        };
        const armL = arm(-1);
        const armR = arm(1);
        parent.add(g);
        return { g, head, armL, armR };
    }
    /* ---------- stations & animation registry ---------- */
    const st = [];
    const anim = [];
    const poster = [26, 2.2, 5.6, 3.4, 24, 4, 6.2, 6.5, 3, 3];
    for (let i = 0; i < N; i++) {
        const g = new THREE.Group();
        g.position.x = i * SP;
        scene.add(g);
        st.push(g);
        anim.push(() => undefined);
    }
    const addAnim = (i, f) => {
        const prev = anim[i];
        anim[i] = (t) => {
            prev(t);
            f(t);
        };
    };
    /* ---------- set: floor, wall, belt ---------- */
    const LEN = (N - 1) * SP + 44;
    const X0 = -22;
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(LEN + 40, 40), M.putty);
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(X0 + LEN / 2, 0, -2);
    floor.receiveShadow = true;
    scene.add(floor);
    // pegboard wall
    const pc = document.createElement("canvas");
    pc.width = pc.height = 64;
    {
        const c = pc.getContext("2d");
        if (c) {
            c.fillStyle = "#e1d6bb";
            c.fillRect(0, 0, 64, 64);
            c.fillStyle = "#b9ac90";
            for (let y = 8; y < 64; y += 16)
                for (let x = 8; x < 64; x += 16) {
                    c.beginPath();
                    c.arc(x, y, 2.4, 0, Math.PI * 2);
                    c.fill();
                }
        }
    }
    const pegTex = new THREE.CanvasTexture(pc);
    pegTex.colorSpace = THREE.SRGBColorSpace;
    pegTex.wrapS = pegTex.wrapT = THREE.RepeatWrapping;
    pegTex.repeat.set((LEN + 40) / 4, 3);
    const wall = new THREE.Mesh(new THREE.PlaneGeometry(LEN + 40, 12), new THREE.MeshLambertMaterial({ map: pegTex }));
    wall.position.set(X0 + LEN / 2, 6, -8);
    wall.receiveShadow = true;
    scene.add(wall);
    // wainscot strip
    const strip = new THREE.Mesh(new THREE.BoxGeometry(LEN + 40, 1.4, 0.2), M.green);
    strip.position.set(X0 + LEN / 2, 0.7, -7.9);
    strip.receiveShadow = true;
    scene.add(strip);
    // belt
    const bc = document.createElement("canvas");
    bc.width = 64;
    bc.height = 32;
    {
        const c = bc.getContext("2d");
        if (c) {
            c.fillStyle = "#55554d";
            c.fillRect(0, 0, 64, 32);
            c.fillStyle = "#68685e";
            c.fillRect(0, 0, 6, 32);
            c.fillRect(32, 0, 6, 32);
        }
    }
    const beltTex = new THREE.CanvasTexture(bc);
    beltTex.colorSpace = THREE.SRGBColorSpace;
    beltTex.wrapS = beltTex.wrapT = THREE.RepeatWrapping;
    beltTex.repeat.set(LEN / 2, 1);
    const beltM = new THREE.MeshStandardMaterial({ map: beltTex, roughness: 0.9 });
    const beltTexes = [{ tex: beltTex, dir: 1 }];
    const beltMat = (len, dir = 1) => {
        const t = beltTex.clone();
        t.needsUpdate = true;
        t.repeat.set(len / 2, 1);
        beltTexes.push({ tex: t, dir });
        return new THREE.MeshStandardMaterial({ map: t, roughness: 0.9 });
    };
    const belt = new THREE.Mesh(new THREE.BoxGeometry(LEN, 0.34, 2.4), [M.steel, M.steel, beltM, M.steel, M.steel, M.steel]);
    belt.position.set(X0 + LEN / 2, BELT_Y - 0.17, 0);
    belt.receiveShadow = true;
    belt.castShadow = true;
    scene.add(belt);
    for (const z of [-1.3, 1.3]) {
        const rail = new THREE.Mesh(new THREE.BoxGeometry(LEN, 0.2, 0.14), M.graphite);
        rail.position.set(X0 + LEN / 2, BELT_Y + 0.02, z);
        rail.castShadow = true;
        scene.add(rail);
    }
    // legs (instanced)
    {
        const nLegs = Math.floor(LEN / 5) * 2;
        const legs = new THREE.InstancedMesh(new THREE.BoxGeometry(0.22, 0.46, 0.22), M.graphite, nLegs);
        const d = new THREE.Object3D();
        for (let k = 0; k < nLegs / 2; k++) {
            for (let s = 0; s < 2; s++) {
                d.position.set(X0 + 2 + k * 5, 0.23, s ? 1.05 : -1.05);
                d.updateMatrix();
                legs.setMatrixAt(k * 2 + s, d.matrix);
            }
        }
        legs.castShadow = true;
        scene.add(legs);
    }
    // floor tape (instanced)
    {
        const nT = Math.floor(LEN / 3);
        const tape = new THREE.InstancedMesh(new THREE.PlaneGeometry(1.5, 0.2), M.orange, nT * 2);
        const d = new THREE.Object3D();
        d.rotation.x = -Math.PI / 2;
        for (let k = 0; k < nT; k++) {
            for (let s = 0; s < 2; s++) {
                d.position.set(X0 + 1 + k * 3, 0.012, s ? 6.2 : -5.2);
                d.updateMatrix();
                tape.setMatrixAt(k * 2 + s, d.matrix);
            }
        }
        tape.receiveShadow = true;
        scene.add(tape);
    }
    // scattered crates (instanced)
    {
        const r = rng(7);
        const spots = [];
        for (let k = 0; k < 40; k++) {
            const x = X0 + 4 + r() * (LEN - 8);
            const near = Math.round(x / SP);
            const dx = Math.abs(x - near * SP);
            if ((near === 2 || near === 8 || near === 9 || near === 6) && dx < 7)
                continue;
            spots.push([x, 0.55 + r() * 0.2, -6.4 + r() * 0.8]);
            if (r() > 0.55)
                spots.push([x + (r() - 0.5) * 0.4, 1.65, -6.4 + r() * 0.4]);
        }
        const crates = new THREE.InstancedMesh(new RoundedBoxGeometry(1.5, 1.1, 1.3, 2, 0.1), M.brown, spots.length);
        const d = new THREE.Object3D();
        spots.forEach((s, k) => {
            d.position.set(s[0], s[1] - 0.0, s[2]);
            d.rotation.y = (r() - 0.5) * 0.3;
            d.scale.setScalar(0.85 + r() * 0.3);
            d.updateMatrix();
            crates.setMatrixAt(k, d.matrix);
        });
        crates.castShadow = true;
        crates.receiveShadow = true;
        scene.add(crates);
    }
    /* shared tiny block geometry */
    const blockGeo = new RoundedBoxGeometry(0.9, 0.7, 0.9, 2, 0.1);
    const slipGeo = new RoundedBoxGeometry(0.8, 0.06, 1.0, 1, 0.02);
    /* ================================================================ */
    /* 0  the pile                                                        */
    /* ================================================================ */
    {
        const g = st[0];
        const r = rng(3);
        const PN = 80;
        const pg = new THREE.IcosahedronGeometry(0.5, 0);
        const pm = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.95, flatShading: true });
        const pile = new THREE.InstancedMesh(pg, pm, PN);
        const items = [];
        for (let k = 0; k < PN; k++) {
            const a = r() * Math.PI * 2;
            const rad = 2.1 * Math.sqrt(r());
            const h = Math.max(0, 1 - rad / 2.1);
            items.push({ x: Math.cos(a) * rad * 1.1, y: BELT_Y + 0.3 + h * 1.5 * r(), z: Math.sin(a) * rad * 0.55, s: 0.55 + r() * 0.55, rot: r() * 6 });
        }
        items.sort((p, q) => p.y - q.y);
        const d = new THREE.Object3D();
        const col = new THREE.Color();
        const tints = [0xf7f2e6, 0xece4d0, 0xfbf8ef, 0xd8d2c0, 0xf2e9d0];
        items.forEach((it, k) => {
            d.position.set(it.x + 1.5, it.y, it.z);
            d.rotation.set(it.rot, it.rot * 1.7, it.rot * 0.6);
            d.scale.set(it.s * 1.1, it.s * 0.8, it.s);
            d.updateMatrix();
            pile.setMatrixAt(k, d.matrix);
            col.setHex(tints[Math.floor(r() * tints.length)]);
            pile.setColorAt(k, col);
        });
        pile.castShadow = true;
        pile.receiveShadow = true;
        pile.count = 40;
        pile.scale.setScalar(1.35);
        pile.position.set(-0.525, -0.217, 0);
        g.add(pile);
        // sticky notes
        const notes = [];
        const nm = [M.ochre, M.orange, M.ochre, M.orange];
        for (let k = 0; k < 4; k++) {
            const n = rb(0.55, 0.04, 0.55, nm[k], g, 0.6 + k * 0.9, 2.1, k % 2 ? 0.5 : -0.4, 0.01);
            n.rotation.set(0.5 + k * 0.3, k, 0.3);
            notes.push(n);
        }
        // chat monitor
        const mon = new THREE.Group();
        mon.position.set(6.6, 0, -3.6);
        mon.rotation.y = -0.3;
        g.add(mon);
        rb(3.6, 2.6, 0.3, M.graphite, mon, 0, 2.1, 0, 0.1);
        rb(0.6, 0.8, 0.4, M.graphite, mon, 0, 0.4, -0.1, 0.05);
        rb(1.8, 0.12, 1.0, M.graphite, mon, 0, 0.06, 0, 0.05);
        label(3.3, 2.3, (c, w, h, l) => {
            c.fillStyle = "#f3ecda";
            c.fillRect(0, 0, w, h);
            const lines = l === "tr"
                ? ["> girişteki hatayı düzelt", "> hayır, DİĞER giriş", "> demin söylemiştim ya...", "> (400 satır yapıştırır)", "> bağlam doldu", "> baştan anlat_"]
                : ["> fix the login bug", "> no, the OTHER login", "> as I said earlier...", "> (pastes 400 lines)", "> context full", "> explain it again_"];
            let size = h * 0.085;
            c.font = `700 ${size}px ${FONT_M}`;
            while (Math.max(...lines.map((s) => c.measureText(s).width)) > w * 0.88) {
                size -= 1;
                c.font = `700 ${size}px ${FONT_M}`;
            }
            c.textBaseline = "top";
            lines.forEach((s, k) => {
                c.fillStyle = k % 2 ? "#b83e0a" : "#2c2c2a";
                c.fillText(s, w * 0.06, h * 0.07 + k * h * 0.15);
            });
        }, mon, 0, 2.1, 0.17, 640);
        addAnim(0, (t) => {
            pile.count = 30 + Math.floor((t * 2.4) % 50);
            notes.forEach((n, k) => {
                n.rotation.z = 0.3 + Math.sin(t * 1.4 + k * 1.7) * 0.18;
            });
        });
        // belt-edge slip stack
        for (let k = 0; k < 3; k++) {
            const s = new THREE.Mesh(slipGeo, M.paper);
            s.position.set(5 + k * 0.1, BELT_Y + 0.05 + k * 0.07, 0.1);
            s.rotation.y = k * 0.4;
            s.castShadow = true;
            g.add(s);
        }
    }
    /* ================================================================ */
    /* 1  the foreman                                                     */
    /* ================================================================ */
    {
        const g = st[1];
        const dais = cyl(2.3, 2.5, 0.35, M.cream, g, 1.5, 0.18, -2.6, 28);
        dais.receiveShadow = true;
        const bot = makeBot(g, M.green, M.cream, 1.55);
        bot.g.position.set(1.5, 0.35, -2.6);
        // clipboard in hand
        const clip = rb(0.9, 1.2, 0.08, M.paper, bot.armR, 0, -0.95, 0.35, 0.03);
        clip.rotation.x = -0.2;
        rb(0.4, 0.12, 0.1, M.steel, bot.armR, 0, -0.38, 0.4, 0.03);
        sign(g, 4.2, 0.9, 1.5, 6.3, -4.6, (l) => tr(l, "MAIN AGENT", "ANA AJAN"), "#e4571b", "#f7f2e6", { scale: 0.62 });
        cyl(0.07, 0.07, 3.4, M.graphite, g, -0.4, 4.6, -4.7, 8);
        cyl(0.07, 0.07, 3.4, M.graphite, g, 3.4, 4.6, -4.7, 8);
        // "you" peg + tin can phone
        const you = new THREE.Group();
        you.position.set(7.4, 0, 2.4);
        g.add(you);
        const body = new THREE.Mesh(new THREE.ConeGeometry(0.55, 1.4, 16), M.cream);
        body.position.y = 0.8;
        body.castShadow = true;
        you.add(body);
        const head = new THREE.Mesh(new THREE.SphereGeometry(0.34, 16, 12), M.cream);
        head.position.y = 1.8;
        head.castShadow = true;
        you.add(head);
        label(1.6, 0.5, (c, w, h, l) => plate(c, w, h, "#2c2c2a", "#f7f2e6", tr(l, "YOU", "SİZ")), you, 0, 0.06, 0.62, 256).rotation.x = -Math.PI / 2 + 0.2;
        cyl(0.2, 0.2, 0.4, M.grey, you, -0.55, 1.35, 0.3, 14).rotation.z = Math.PI / 2;
        const canB = cyl(0.2, 0.2, 0.4, M.grey, g, 3.5, 2.2, -2.1, 14);
        canB.rotation.z = Math.PI / 2;
        const p0 = new THREE.Vector3(6.8, 1.35, 2.7);
        const p1 = new THREE.Vector3(3.3, 2.2, -2.1);
        const mid = p0.clone().lerp(p1, 0.5);
        mid.y -= 0.9;
        const string = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([p0, mid, p1]), 24, 0.025, 5), M.graphite);
        string.castShadow = true;
        g.add(string);
        // the single goal slip travelling on belt toward foreman station exit
        const slip = new THREE.Mesh(slipGeo, M.orange);
        slip.castShadow = true;
        g.add(slip);
        addAnim(1, (t) => {
            bot.armR.rotation.x = -0.5 + Math.sin(t * 2.2) * 0.12;
            bot.armL.rotation.z = -0.2 + Math.sin(t * 1.3) * 0.1;
            bot.head.rotation.y = Math.sin(t * 0.9) * 0.25;
            const u = (t * 0.12) % 1;
            slip.position.set(-9 + u * 18, BELT_Y + 0.05, 0);
        });
    }
    /* ================================================================ */
    /* 2  the sorter                                                      */
    /* ================================================================ */
    {
        const g = st[2];
        // machine straddling the belt
        for (const z of [-1.9, 1.9])
            rb(1.2, 3.6, 1.0, M.green, g, -3, 1.8, z, 0.15);
        rb(4.4, 1.1, 4.8, M.green, g, -3, 3.9, 0, 0.18);
        const hopper = cyl(1.9, 0.9, 1.2, M.orange, g, -3, 5.0, 0, 4);
        hopper.rotation.y = Math.PI / 4;
        label(3.4, 0.7, (c, w, h, l) => plate(c, w, h, "#f7f2e6", "#2c2c2a", tr(l, "SORTER", "AYIRICI"), { scale: 0.6 }), g, -3, 3.9, 2.42);
        // crate on belt
        const crate = new THREE.Group();
        g.add(crate);
        rb(1.5, 0.95, 1.5, M.brown, crate, 0, 0.5, 0, 0.1);
        rb(1.56, 0.1, 1.56, M.graphite, crate, 0, 0.8, 0, 0.03);
        rb(1.56, 0.1, 1.56, M.graphite, crate, 0, 0.25, 0, 0.03);
        // lanes
        const lanes = [-3.6, 0, 3.6];
        for (const lz of [-3.6, 3.6]) {
            const lane = rb(10, 0.3, 1.5, M.steel, g, 4.4, BELT_Y - 0.3, lz, 0.05);
            lane.receiveShadow = true;
            const top = new THREE.Mesh(new THREE.PlaneGeometry(10, 1.3), beltMat(10));
            top.rotation.x = -Math.PI / 2;
            top.position.set(4.4, BELT_Y - 0.14, lz);
            g.add(top);
        }
        // blocks
        const cols = [M.orange, M.ochre, M.cream, M.green, M.orange];
        const tb = [];
        for (let k = 0; k < 5; k++) {
            const b = new THREE.Mesh(blockGeo, cols[k]);
            b.castShadow = true;
            b.receiveShadow = true;
            g.add(b);
            tb.push(b);
        }
        // plan board (DAG)
        const board = new THREE.Group();
        board.position.set(4.5, 4.6, -7.4);
        g.add(board);
        rb(7.2, 4.4, 0.2, M.graphite, board, 0, 0, 0, 0.08);
        rb(6.8, 4.0, 0.06, M.paper, board, 0, 0, 0.12, 0.03, false);
        const nodes = [
            [-2.5, 0.2],
            [-0.6, 1.2],
            [-0.6, -0.9],
            [1.5, 0.2],
            [2.8, 1.2],
        ];
        const edges = [[0, 1], [0, 2], [1, 3], [2, 3], [3, 4]];
        for (const [a, b] of edges) {
            const dx = nodes[b][0] - nodes[a][0];
            const dy = nodes[b][1] - nodes[a][1];
            const e = new THREE.Mesh(new THREE.BoxGeometry(Math.hypot(dx, dy), 0.07, 0.04), M.graphite);
            e.position.set((nodes[a][0] + nodes[b][0]) / 2, (nodes[a][1] + nodes[b][1]) / 2, 0.18);
            e.rotation.z = Math.atan2(dy, dx);
            board.add(e);
        }
        nodes.forEach((n, k) => {
            const nd = cyl(0.3, 0.3, 0.12, [M.orange, M.ochre, M.ochre, M.green, M.cream][k], board, n[0], n[1], 0.2, 20);
            nd.rotation.x = Math.PI / 2;
        });
        label(5.4, 0.55, (c, w, h, l) => plate(c, w, h, "rgba(0,0,0,0)", "#b83e0a", tr(l, "PLAN: WAITING FOR YOUR OK", "PLAN: ONAYINIZI BEKLİYOR"), { mono: true, scale: 0.5 }), board, 0, -1.65, 0.17, 640);
        addAnim(2, (t) => {
            const T = 12;
            const u = (t % T) / T;
            // crate: slides in, stays under the machine, shrinks as it opens
            const cx = lerp(-12, -3, smooth(0, 0.28, u));
            crate.position.set(cx, BELT_Y, 0);
            crate.scale.setScalar(1 - smooth(0.3, 0.38, u));
            for (let k = 0; k < 5; k++) {
                const b = tb[k];
                const lane = [1, 0, 2, 1, 0][k];
                const start = 0.34 + k * 0.045;
                const p = clamp01((u - start) / 0.5);
                const dep = k === 3 ? clamp01((u - 0.82) / 0.1) : 1; // dependent block waits
                let x = lerp(-2, 8, smooth(0, 1, p));
                const z = lanes[lane] * smooth(0.0, 0.45, p);
                if (k === 3)
                    x = Math.min(x, lerp(5.4, 9, dep));
                b.visible = u > start;
                b.position.set(x, BELT_Y + 0.37, z);
                b.scale.setScalar(smooth(0, 0.1, p));
                // fade the block away at the end of the lane
                if (u > 0.93)
                    b.scale.setScalar(1 - smooth(0.93, 0.99, u));
            }
        });
    }
    /* ================================================================ */
    /* 3  the booths                                                      */
    /* ================================================================ */
    {
        const g = st[3];
        const wbots = [];
        const bx = [-6.5, 0, 6.5];
        const bc2 = [M.orange, M.ochre, M.cream];
        bx.forEach((x, k) => {
            const b = new THREE.Group();
            b.position.set(x, 0, 0);
            g.add(b);
            // frame
            for (const px of [-2.4, 2.4])
                for (const pz of [-2.6, 2.6])
                    rb(0.18, 4.2, 0.18, M.graphite, b, px, 2.1, pz, 0.04);
            rb(5.0, 0.16, 5.4, M.graphite, b, 0, 4.2, 0, 0.04);
            // glass panes
            for (const pz of [-2.6, 2.6]) {
                const p = new THREE.Mesh(new THREE.BoxGeometry(4.7, 4.0, 0.05), M.glass);
                p.position.set(0, 2.1, pz);
                b.add(p);
            }
            // floor plate
            rb(5.0, 0.12, 5.4, M.cream, b, 0, 0.06, 0, 0.03).receiveShadow = true;
            // worker + block
            const bot = makeBot(b, M.green, M.cream, 0.7);
            bot.g.position.set(-1.1, 0.12, -1.6);
            bot.g.rotation.y = 0.5;
            wbots.push({ arm: bot.armR, head: bot.head });
            const blk = new THREE.Mesh(blockGeo, bc2[k]);
            blk.position.set(0.5, BELT_Y + 0.35, 0);
            blk.castShadow = true;
            b.add(blk);
            // sign
            sign(b, 3.4, 0.7, 0, 4.85, 2.6, () => `worktree / a${k + 1}`, "#f7f2e6", "#2c2c2a", { mono: true, scale: 0.46 });
        });
        // your repo
        const repo = new THREE.Group();
        repo.position.set(0, 0, 5.2);
        g.add(repo);
        rb(2.2, 1.5, 1.2, M.cream, repo, 0, 0.75, 0, 0.12);
        rb(2.3, 0.14, 1.3, M.putty, repo, 0, 1.55, 0, 0.05);
        label(2.0, 0.6, (c, w, h, l) => plate(c, w, h, "#2f6b4f", "#f7f2e6", tr(l, "YOUR REPO", "SİZİN DEPO"), { scale: 0.5 }), repo, 0, 0.95, 0.62);
        label(2.0, 0.34, (c, w, h, l) => plate(c, w, h, "rgba(0,0,0,0)", "#2c2c2a", tr(l, "untouched", "dokunulmadı"), { mono: true, scale: 0.6 }), repo, 0, 0.45, 0.62);
        addAnim(3, (t) => {
            wbots.forEach((w, k) => {
                w.arm.rotation.x = -0.9 + Math.sin(t * 5 + k * 1.3) * 0.55;
                w.head.rotation.x = 0.15 + Math.sin(t * 2.5 + k) * 0.07;
            });
        });
    }
    /* ================================================================ */
    /* 4  the stamps                                                      */
    /* ================================================================ */
    let stampFlag = null;
    {
        const g = st[4];
        const ax = [-5.4, -1.8, 1.8, 5.4];
        const names = [
            (l) => "1 " + tr(l, "PRECHECK", "ÖN KONTROL"),
            (l) => "2 " + tr(l, "AUTOFIX", "DÜZELTME"),
            (l) => "3 " + tr(l, "GATE", "KAPI"),
            (l) => "4 " + tr(l, "COMPRESS", "SIKIŞTIR"),
        ];
        const ac = [M.cream, M.green, M.orange, M.ochre];
        const pistons = [];
        ax.forEach((x, k) => {
            const a = new THREE.Group();
            a.position.set(x, 0, 0);
            g.add(a);
            for (const z of [-1.7, 1.7])
                rb(0.5, 3.6, 0.5, ac[k], a, 0, 1.8, z, 0.1);
            rb(0.9, 0.7, 4.0, ac[k], a, 0, 3.6, 0, 0.12);
            const ps = cyl(0.3, 0.3, 1.2, M.steel, a, 0, 2.7, 0, 16);
            const pad = cyl(0.62, 0.62, 0.25, M.graphite, ps, 0, -0.7, 0, 20);
            pad.castShadow = true;
            pistons.push(ps);
            sign(a, 2.9, 0.62, 0, 4.4, 0.2, names[k], "#f7f2e6", "#2c2c2a", { scale: 0.56 });
            // bridge sign faces camera: rotate to face +z (already)
        });
        // gate kicker arm on -z side
        const kick = new THREE.Group();
        kick.position.set(ax[2], BELT_Y + 0.4, -2.6);
        g.add(kick);
        rb(0.5, 0.5, 2.6, M.red, kick, 0, 0, 0.3, 0.1);
        rb(1.3, 0.8, 0.3, M.graphite, kick, 0, 0, 1.6, 0.06);
        rb(1.0, 1.2, 1.0, M.graphite, g, ax[2], 0.6, -3.7, 0.1);
        // return lane (front, running backwards)
        const ret = rb(13, 0.3, 1.5, M.steel, g, -4.2, BELT_Y - 0.3, 3.4, 0.05);
        ret.receiveShadow = true;
        const retTop = new THREE.Mesh(new THREE.PlaneGeometry(13, 1.3), beltMat(13, -1));
        retTop.rotation.x = -Math.PI / 2;
        retTop.position.set(-4.2, BELT_Y - 0.14, 3.4);
        g.add(retTop);
        label(7, 0.7, (c, w, h, l) => plate(c, w, h, "rgba(0,0,0,0)", "#2c2c2a", tr(l, "<< back to the worker, with a short digest", "<< işçiye geri, kısa bir özetle"), { mono: true, scale: 0.6 }), g, -3.2, 0.05, 4.6, 900).rotation.x = -Math.PI / 2;
        // escalated flag
        const flag = new THREE.Group();
        flag.position.set(ax[2] - 0.2, 0, 5.2);
        g.add(flag);
        cyl(0.07, 0.07, 6, M.graphite, flag, 0, 3, 0, 8);
        const cloth = new THREE.Group();
        flag.add(cloth);
        label(3.0, 1.1, (c, w, h) => plate(c, w, h, "#c23a22", "#f7f2e6", "ESCALATED", { scale: 0.5 }), cloth, 1.5, 0, 0, 512);
        stampFlag = cloth;
        cloth.position.set(0.05, 1, 0);
        // blocks A (passes) and B (fails twice)
        const mk = (m) => {
            const b = new THREE.Mesh(blockGeo, m);
            b.castShadow = true;
            g.add(b);
            return b;
        };
        const bA = mk(M.cream);
        const bB = mk(M.ochre);
        const redM = M.red;
        const XA = -9.5;
        const V = 2.2;
        const GX = ax[2];
        const d1 = (GX - 1.0 - XA) / V;
        const BACK = 3.4;
        addAnim(4, (t) => {
            const tt = t % 34;
            // Block A runs the whole line
            const xa = XA + V * tt;
            bA.visible = xa < 12;
            const squash = smooth(ax[3] - 0.4, ax[3] + 0.8, xa);
            bA.scale.set(1 + squash * 0.25, 1 - squash * 0.45, 1 + squash * 0.25);
            bA.position.set(xa, BELT_Y + 0.37 - squash * 0.12, 0);
            // Block B fails the gate twice
            let s = tt - 3;
            let xb = XA;
            let zb = 0;
            let flagU = 0;
            let bad = false;
            if (s < 0) {
                xb = XA - 9;
            }
            else if (s < d1) {
                xb = XA + V * s;
            }
            else if ((s -= d1) < 0.7) {
                xb = GX - 1.0;
                zb = BACK * smooth(0, 1, s / 0.6);
                bad = true;
            }
            else if ((s -= 0.7) < d1) {
                xb = GX - 1.0 - V * s;
                zb = BACK;
                bad = true;
            }
            else if ((s -= d1) < 0.8) {
                xb = XA;
                zb = BACK * (1 - smooth(0, 1, s / 0.8));
            }
            else if ((s -= 0.8) < d1) {
                xb = XA + V * s;
            }
            else {
                s -= d1;
                xb = GX - 1.0;
                zb = BACK * smooth(0, 1, s / 0.6);
                bad = true;
                flagU = smooth(0.8, 2.2, s);
            }
            bB.position.set(xb, BELT_Y + 0.37, zb);
            bB.material = bad || (xb > GX - 1.6 && xb < GX - 0.4) ? redM : M.ochre;
            if (stampFlag)
                stampFlag.position.y = lerp(0.6, 4.8, flagU);
            for (let k = 0; k < 4; k++) {
                const da = Math.abs(xa - ax[k]);
                const db = zb < 1 ? Math.abs(xb - ax[k]) : 9;
                const pr = 1 - smooth(0.1, 1.5, Math.min(da, db));
                pistons[k].position.y = 3.0 - pr * 1.55;
            }
            const kd = bad && s >= 0 && zb > 0.01 && xb > GX - 1.1 ? Math.min(1, zb / BACK) : 0;
            kick.position.z = -2.6 + kd * 2.7;
        });
    }
    /* ================================================================ */
    /* 5  the inspector                                                   */
    /* ================================================================ */
    {
        const S = new THREE.Group();
        S.position.x = 1.5;
        st[5].add(S);
        // pedestal + block under dome
        cyl(1.6, 1.8, 0.7, M.cream, S, 0, 0.35, 0, 28).receiveShadow = true;
        const turn = new THREE.Group();
        turn.position.set(0, 0.7, 0);
        S.add(turn);
        const blk = new THREE.Mesh(blockGeo, M.orange);
        blk.scale.setScalar(1.6);
        blk.position.y = 0.6;
        blk.castShadow = true;
        turn.add(blk);
        const dome = new THREE.Mesh(new THREE.SphereGeometry(1.7, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), M.glass);
        dome.position.y = 0.7;
        S.add(dome);
        cyl(1.74, 1.74, 0.1, M.graphite, S, 0, 0.72, 0, 28);
        label(2.8, 0.6, (c, w, h, l) => plate(c, w, h, "#2c2c2a", "#f7f2e6", tr(l, "READ-ONLY", "SALT OKUNUR"), { mono: true, scale: 0.46 }), S, 0, 0.45, 1.85).rotation.x = -0.15;
        // inspector: cone body, big round head, magnifier
        const insp = new THREE.Group();
        insp.position.set(4.4, 0, 0.6);
        insp.rotation.y = -0.6;
        S.add(insp);
        const cone = new THREE.Mesh(new THREE.ConeGeometry(1.15, 3.1, 4), M.ochre);
        cone.position.y = 1.55;
        cone.rotation.y = Math.PI / 4;
        cone.castShadow = true;
        insp.add(cone);
        const ihead = new THREE.Mesh(new THREE.SphereGeometry(0.75, 20, 14), M.cream);
        ihead.position.y = 3.5;
        ihead.castShadow = true;
        insp.add(ihead);
        const eye = new THREE.Mesh(new THREE.TorusGeometry(0.32, 0.07, 8, 20), M.graphite);
        eye.position.set(0, 3.6, 0.7);
        insp.add(eye);
        const pupil = new THREE.Mesh(new THREE.CircleGeometry(0.28, 20), M.graphite);
        pupil.position.set(0, 3.6, 0.72);
        insp.add(pupil);
        const hat = new THREE.Mesh(new THREE.CylinderGeometry(0.55, 0.8, 0.5, 4), M.graphite);
        hat.position.y = 4.35;
        hat.rotation.y = Math.PI / 4;
        insp.add(hat);
        const loupe = new THREE.Group();
        loupe.position.set(-1.0, 2.2, 0.9);
        insp.add(loupe);
        cyl(0.05, 0.05, 1.2, M.graphite, loupe, 0.3, -0.6, 0, 8).rotation.z = -0.4;
        const ring = new THREE.Mesh(new THREE.TorusGeometry(0.5, 0.08, 8, 24), M.graphite);
        ring.position.set(-0.1, 0.1, 0);
        loupe.add(ring);
        const lens = new THREE.Mesh(new THREE.CircleGeometry(0.5, 24), M.glass);
        lens.position.set(-0.1, 0.1, 0);
        loupe.add(lens);
        // worker on the left, turned away
        const worker = makeBot(S, M.green, M.cream, 1.0);
        worker.g.position.set(-4.4, 0, 0.6);
        worker.g.rotation.y = 0.5;
        label(2.6, 0.5, (c, w, h, l) => plate(c, w, h, "#2f6b4f", "#f7f2e6", tr(l, "WORKER / FAMILY A", "İŞÇİ / AİLE A"), { mono: true, scale: 0.46 }), S, -4.4, 0.04, 2.0, 400).rotation.x = -Math.PI / 2;
        label(2.6, 0.5, (c, w, h, l) => plate(c, w, h, "#dba11d", "#2c2c2a", tr(l, "VERIFIER / FAMILY B", "DENETÇİ / AİLE B"), { mono: true, scale: 0.42 }), S, 4.6, 0.04, 2.6, 400).rotation.x = -Math.PI / 2;
        addAnim(5, (t) => {
            turn.rotation.y = t * 0.5;
            loupe.rotation.z = Math.sin(t * 1.2) * 0.12;
            loupe.position.x = -1.0 + Math.sin(t * 0.8) * 0.15;
            ihead.rotation.y = Math.sin(t * 0.7) * 0.2;
            worker.armR.rotation.x = -0.1 + Math.sin(t * 1.5) * 0.05;
        });
    }
    /* ================================================================ */
    /* 6  the lever                                                       */
    /* ================================================================ */
    {
        const g = st[6];
        // gate posts and barrier
        for (const z of [-1.9, 1.9])
            rb(0.7, 3.8, 0.7, M.graphite, g, 5.5, 1.9, z, 0.12);
        rb(0.9, 0.5, 4.6, M.orange, g, 5.5, 4.0, 0, 0.12);
        const bar = new THREE.Group();
        bar.position.set(5.5, 0.95, -1.6);
        g.add(bar);
        rb(0.3, 0.36, 3.4, M.red, bar, 0, 0, 1.7, 0.08);
        for (let k = 0; k < 4; k++)
            rb(0.32, 0.38, 0.4, M.paper, bar, 0, 0, 0.5 + k * 0.85, 0.02, false);
        // pedestal + lever, on YOUR side (front)
        const ped = new THREE.Group();
        ped.position.set(0.8, 0, 4.2);
        g.add(ped);
        rb(2.2, 1.4, 1.8, M.orange, ped, 0, 0.7, 0, 0.14);
        rb(2.4, 0.2, 2.0, M.graphite, ped, 0, 1.45, 0, 0.06);
        const slot = rb(0.3, 0.1, 1.2, M.graphite, ped, 0, 1.58, 0, 0.03, false);
        slot.castShadow = false;
        const lever = new THREE.Group();
        lever.position.set(0, 1.6, 0);
        ped.add(lever);
        cyl(0.1, 0.1, 2.4, M.steel, lever, 0, 1.2, 0, 10);
        const knob = new THREE.Mesh(new THREE.SphereGeometry(0.42, 18, 14), M.red);
        knob.position.y = 2.5;
        knob.castShadow = true;
        lever.add(knob);
        label(2.0, 0.55, (c, w, h, l) => plate(c, w, h, "#f7f2e6", "#2c2c2a", tr(l, "APPROVE", "ONAYLA"), { scale: 0.62 }), ped, 0, 0.9, 0.93);
        // merge card board (illustration)
        const card = new THREE.Group();
        card.position.set(-1.8, 3.9, -5.2);
        card.rotation.y = 0.12;
        g.add(card);
        rb(3.8, 3.2, 0.14, M.graphite, card, 0, 0, 0, 0.06);
        label(3.5, 2.9, (c, w, h, l) => {
            c.fillStyle = "#f7f2e6";
            c.fillRect(0, 0, w, h);
            c.fillStyle = "#2c2c2a";
            c.font = `800 ${h * 0.11}px ${FONT_C}`;
            c.textBaseline = "top";
            c.fillText(tr(l, "MERGE CARD", "MERGE KARTI"), w * 0.07, h * 0.06);
            c.font = `700 ${h * 0.065}px ${FONT_M}`;
            const rows = [
                tr(l, "diff        staged", "diff        hazır"),
                tr(l, "gates       passed", "kapılar     geçti"),
                tr(l, "verifier    read-only", "denetçi     salt okunur"),
                tr(l, "minor notes 2 waiting", "küçük not   2 bekliyor"),
            ];
            rows.forEach((s, k) => c.fillText(s, w * 0.07, h * (0.26 + k * 0.1)));
            c.fillStyle = "#2f6b4f";
            c.fillRect(w * 0.07, h * 0.72, w * 0.4, h * 0.17);
            c.fillStyle = "#c23a22";
            c.fillRect(w * 0.53, h * 0.72, w * 0.4, h * 0.17);
            c.fillStyle = "#f7f2e6";
            c.textAlign = "center";
            c.textBaseline = "middle";
            c.font = `800 ${h * 0.085}px ${FONT_C}`;
            c.fillText(tr(l, "MERGE", "BİRLEŞTİR"), w * 0.27, h * 0.805);
            c.fillText(tr(l, "REJECT", "REDDET"), w * 0.73, h * 0.805);
            c.fillStyle = "#b83e0a";
            c.font = `700 ${h * 0.05}px ${FONT_M}`;
            c.textAlign = "right";
            c.fillText(tr(l, "illustration", "örnek çizim"), w * 0.95, h * 0.95);
        }, card, 0, 0, 0.09, 640);
        // staged block that waits at gate, then goes through
        const blk = new THREE.Mesh(blockGeo, M.green);
        blk.castShadow = true;
        g.add(blk);
        // landed stamp
        const merged = label(2.6, 0.7, (c, w, h, l) => plate(c, w, h, "#2f6b4f", "#f7f2e6", tr(l, "MERGED", "BİRLEŞTİ"), { scale: 0.6 }), g, 9.4, 3.4, 0.9);
        addAnim(6, (t) => {
            const T = 12;
            const u = (t % T) / T;
            const pull = smooth(0.42, 0.5, u) * (1 - smooth(0.86, 0.94, u));
            lever.rotation.z = lerp(0.55, -0.55, pull); // tilts toward the viewer's left when pulled
            bar.rotation.z = 0;
            bar.position.y = lerp(0.95, 3.1, smooth(0.5, 0.6, u) * (1 - smooth(0.86, 0.94, u)));
            let x;
            if (u < 0.15)
                x = lerp(-9, 3.8, smooth(0, 0.15, u));
            else if (u < 0.55)
                x = 3.8;
            else
                x = lerp(3.8, 12, smooth(0.55, 0.85, u));
            blk.position.set(x, BELT_Y + 0.37, 0);
            blk.visible = u < 0.9;
            merged.visible = u > 0.78 && u < 0.97;
        });
    }
    /* ================================================================ */
    /* 7  the ledger                                                      */
    /* ================================================================ */
    {
        const g = st[7];
        const desk = new THREE.Group();
        desk.position.set(-1, 0, -3.2);
        g.add(desk);
        rb(8.2, 2.2, 3.4, M.graphite, desk, 0, 1.1, 0, 0.14);
        rb(8.4, 0.2, 3.6, M.orange, desk, 0, 2.3, 0, 0.06);
        // open ledger
        const page = (sx) => {
            const p = rb(3.0, 0.1, 2.5, M.paper, desk, sx * 1.55, 2.5, 0.0, 0.03);
            p.rotation.z = -sx * 0.06;
            label(2.8, 2.3, (c, w, h, l) => {
                c.fillStyle = "#f7f2e6";
                c.fillRect(0, 0, w, h);
                c.strokeStyle = "#cfc6b0";
                c.lineWidth = 2;
                for (let k = 1; k < 8; k++) {
                    c.beginPath();
                    c.moveTo(w * 0.05, h * (0.1 + k * 0.11));
                    c.lineTo(w * 0.95, h * (0.1 + k * 0.11));
                    c.stroke();
                }
                c.fillStyle = "#2c2c2a";
                c.font = `800 ${h * 0.12}px ${FONT_C}`;
                c.textBaseline = "top";
                c.fillText(sx < 0 ? "A" : "B", w * 0.07, h * 0.02);
                c.font = `700 ${h * 0.075}px ${FONT_M}`;
                c.fillStyle = sx < 0 ? "#2f6b4f" : "#b83e0a";
                const rows = sx < 0 ? ["ok", "ok", "fail", "ok", "ok", "ok"] : ["ok", "fail", "fail", "ok", "fail", "ok"];
                rows.forEach((s, k) => c.fillText(`run ${k + 1}   ${s}`, w * 0.07, h * (0.2 + k * 0.11)));
                void l;
            }, p, 0, 0.06, 0, 400).rotation.x = -Math.PI / 2;
        };
        page(-1);
        page(1);
        // SQLite drum
        const db = new THREE.Group();
        db.position.set(-6.8, 0, -1.2);
        g.add(db);
        for (let k = 0; k < 3; k++) {
            cyl(1.2, 1.2, 0.8, k === 1 ? M.cream : M.green, db, 0, 0.45 + k * 0.85, 0, 28);
        }
        label(2.0, 0.5, (c, w, h) => plate(c, w, h, "#f7f2e6", "#2c2c2a", "~/.aios/lab.db", { mono: true, scale: 0.5 }), db, 0, 1.3, 1.22, 400);
        label(1.6, 0.4, (c, w, h, l) => plate(c, w, h, "#2c2c2a", "#f7f2e6", tr(l, "LOCAL SQLITE", "YEREL SQLITE"), { mono: true, scale: 0.5 }), db, 0, 0.45, 1.22, 400);
        // printer + policy slip
        const prn = new THREE.Group();
        prn.position.set(6.3, 0, 1.6);
        g.add(prn);
        rb(2.6, 1.6, 2.2, M.cream, prn, 0, 0.8, 0, 0.14);
        rb(2.0, 0.12, 0.5, M.graphite, prn, 0, 1.35, 1.1, 0.04);
        const slip = new THREE.Group();
        slip.position.set(0, 1.0, 1.1);
        prn.add(slip);
        const sp = rb(1.8, 0.05, 2.6, M.paper, slip, 0, 0, 1.3, 0.02);
        sp.castShadow = true;
        label(1.7, 2.4, (c, w, h, l) => {
            c.fillStyle = "#f7f2e6";
            c.fillRect(0, 0, w, h);
            c.fillStyle = "#2c2c2a";
            c.font = `700 ${h * 0.072}px ${FONT_M}`;
            c.textBaseline = "top";
            const rows = ["routing_policy.yaml", "- reviewer: B", "+ reviewer: C", "  max_attempts: 2"];
            rows.forEach((s, k) => {
                c.fillStyle = s.startsWith("+") ? "#2f6b4f" : s.startsWith("-") ? "#c23a22" : "#2c2c2a";
                c.fillText(s, w * 0.06, h * (0.06 + k * 0.1));
            });
            c.fillStyle = "#b83e0a";
            c.font = `800 ${h * 0.1}px ${FONT_C}`;
            c.fillText(tr(l, "APPROVE?", "ONAY?"), w * 0.06, h * 0.55);
        }, slip, 0, 0.04, 1.3, 320).rotation.x = -Math.PI / 2;
        // A/B race lanes
        const lanesZ = [3.2, 5.0];
        lanesZ.forEach((z, k) => {
            rb(9, 0.3, 1.4, M.steel, g, -2, BELT_Y - 0.3, z, 0.05);
            const top = new THREE.Mesh(new THREE.PlaneGeometry(9, 1.2), beltMat(9));
            top.rotation.x = -Math.PI / 2;
            top.position.set(-2, BELT_Y - 0.14, z);
            g.add(top);
            label(0.9, 0.9, (c, w, h) => plate(c, w, h, k ? "#dba11d" : "#2f6b4f", k ? "#2c2c2a" : "#f7f2e6", k ? "B" : "A", { scale: 0.75 }), g, -6.8, 0.8, z + 0.0, 128).rotation.x = 0;
        });
        const rA = new THREE.Mesh(blockGeo, M.green);
        const rB = new THREE.Mesh(blockGeo, M.ochre);
        rA.scale.setScalar(0.8);
        rB.scale.setScalar(0.8);
        rA.castShadow = rB.castShadow = true;
        g.add(rA, rB);
        addAnim(7, (t) => {
            const T = 9;
            const u = (t % T) / T;
            rA.position.set(lerp(-6, 2, smooth(0, 0.8, u)), BELT_Y + 0.3, 3.2);
            rB.position.set(lerp(-6, 2, smooth(0.05, 0.92, u)), BELT_Y + 0.3, 5.0);
            const p = smooth(0.2, 0.7, (t % 14) / 14);
            slip.position.z = lerp(0.3, 1.1, p);
            slip.scale.z = Math.max(0.01, p);
            slip.visible = p > 0.02;
        });
    }
    /* ================================================================ */
    /* 8  your desk                                                       */
    /* ================================================================ */
    {
        const g = st[8];
        rb(21, 1.0, 15, M.desk, g, 0, 0.4, 0.5, 0.15).receiveShadow = true;
        const D = new THREE.Group();
        D.position.y = 0.57;
        g.add(D);
        // laptop
        const lap = new THREE.Group();
        lap.position.set(-9.2, 0.35, 4.4);
        lap.rotation.y = 0.3;
        D.add(lap);
        rb(4.0, 0.16, 2.8, M.steel, lap, 0, 0.08, 0, 0.06);
        const scr = new THREE.Group();
        scr.position.set(0, 0.16, -1.35);
        scr.rotation.x = -0.28;
        lap.add(scr);
        rb(4.0, 2.6, 0.14, M.steel, scr, 0, 1.3, 0, 0.06);
        label(3.7, 2.3, (c, w, h, l) => {
            c.fillStyle = "#f3ecda";
            c.fillRect(0, 0, w, h);
            c.fillStyle = "#2c2c2a";
            c.font = `800 ${h * 0.13}px ${FONT_C}`;
            c.textBaseline = "top";
            c.fillText("aios serve", w * 0.06, h * 0.07);
            c.font = `700 ${h * 0.075}px ${FONT_M}`;
            c.fillStyle = "#2f6b4f";
            c.fillText("127.0.0.1:7337", w * 0.06, h * 0.32);
            c.fillStyle = "#2c2c2a";
            c.fillText(tr(l, "claude   ready", "claude   hazır"), w * 0.06, h * 0.5);
            c.fillText(tr(l, "codex    ready", "codex    hazır"), w * 0.06, h * 0.61);
            c.fillText(tr(l, "local    ready", "yerel    hazır"), w * 0.06, h * 0.72);
        }, scr, 0, 1.3, 0.08, 512);
        // mug
        const mug = new THREE.Group();
        mug.position.set(10, 0.33, 4.6);
        D.add(mug);
        cyl(0.6, 0.55, 1.1, M.orange, mug, 0, 0.55, 0, 24);
        const handle = new THREE.Mesh(new THREE.TorusGeometry(0.32, 0.08, 8, 16, Math.PI), M.orange);
        handle.position.set(0.62, 0.6, 0);
        handle.rotation.z = -Math.PI / 2;
        mug.add(handle);
        // notebook + pencil
        rb(2.2, 0.2, 3.0, M.green, D, 6.2, 0.45, 5.2, 0.05).rotation.y = -0.2;
        rb(0.14, 0.14, 2.2, M.ochre, D, 8.4, 0.5, 4.8, 0.04).rotation.y = 0.6;
        // the miniature workshop on a bench
        const bench = new THREE.Group();
        bench.position.set(-0.5, 0.33, 1.6);
        D.add(bench);
        rb(8.6, 0.45, 4.2, M.cream, bench, 0, 0.22, 0, 0.12);
        const mb = rb(7.8, 0.2, 1.0, M.graphite, bench, 0, 0.55, 0.9, 0.05);
        mb.receiveShadow = true;
        const f = makeBot(bench, M.green, M.cream, 0.55);
        f.g.position.set(-2.8, 0.4, -0.9);
        const insp = new THREE.Mesh(new THREE.ConeGeometry(0.55, 1.5, 4), M.ochre);
        insp.position.set(-0.4, 1.15, -0.9);
        insp.rotation.y = Math.PI / 4;
        insp.castShadow = true;
        bench.add(insp);
        const ih = new THREE.Mesh(new THREE.SphereGeometry(0.34, 14, 10), M.cream);
        ih.position.set(-0.4, 2.0, -0.9);
        ih.castShadow = true;
        bench.add(ih);
        // mini lever
        rb(0.8, 0.6, 0.8, M.orange, bench, 2.2, 0.7, -0.9, 0.08);
        cyl(0.04, 0.04, 0.9, M.steel, bench, 2.2, 1.3, -0.9, 8);
        const mk = new THREE.Mesh(new THREE.SphereGeometry(0.17, 10, 8), M.red);
        mk.position.set(2.2, 1.78, -0.9);
        bench.add(mk);
        // mini blocks on belt
        const mbk = [M.orange, M.ochre, M.green].map((m) => {
            const b = new THREE.Mesh(blockGeo, m);
            b.scale.setScalar(0.5);
            b.castShadow = true;
            bench.add(b);
            return b;
        });
        // 4 sockets on the back
        const sockets = [
            { name: "CLAUDE CODE", x: -7.2, m: M.orange },
            { name: "CODEX", x: -2.4, m: M.green },
            { name: "ANTIGRAVITY", x: 2.4, m: M.ochre },
            { name: "OLLAMA / LM STUDIO", x: 7.2, m: M.graphite },
        ];
        const strip2 = rb(21, 0.7, 1.4, M.steel, D, 0, 0.58, -5.4, 0.12);
        strip2.receiveShadow = true;
        const cordMats = [M.orange, M.green, M.ochre, M.graphite];
        sockets.forEach((s, k) => {
            const box = rb(4.2, 1.6, 1.1, s.m, D, s.x, 1.05, -5.6, 0.14);
            box.position.y = 1.2;
            const textCol = k === 2 || k === 0 ? "#2c2c2a" : "#f7f2e6";
            const bg = k === 0 ? "#e4571b" : k === 1 ? "#2f6b4f" : k === 2 ? "#dba11d" : "#2c2c2a";
            label(3.8, 0.7, (c, w, h) => plate(c, w, h, bg, k === 0 ? "#f7f2e6" : textCol, s.name, { scale: 0.52 }), D, s.x, 1.45, -5.03, 512);
            // outlets
            for (const ox of [-0.7, 0.7]) {
                const hole = rb(0.18, 0.5, 0.06, M.graphite, D, s.x + ox, 0.82, -5.04, 0.02, false);
                hole.castShadow = false;
            }
            // cord from bench to plug
            const a = new THREE.Vector3(-2.6 + k * 1.9, 1.0, 1.0);
            const e = new THREE.Vector3(s.x, 0.85, -4.9);
            const midp = new THREE.Vector3((a.x + e.x) / 2, 0.45, (a.z + e.z) / 2 + 1.2);
            const cord = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([a, midp, e]), 36, 0.1, 6), cordMats[k]);
            cord.castShadow = true;
            D.add(cord);
            const plug = rb(0.5, 0.5, 0.5, cordMats[k], D, s.x, 0.85, -4.85, 0.08);
            plug.castShadow = true;
        });
        // loopback: cord from bench to itself
        const l0 = new THREE.Vector3(2.9, 1.2, 1.9);
        const l1 = new THREE.Vector3(4.6, 1.3, 3.7);
        const l2 = new THREE.Vector3(1.6, 1.3, 3.9);
        const l3 = new THREE.Vector3(0.6, 0.9, 2.1);
        const loop = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([l0, l1, l2, l3]), 40, 0.09, 6), M.cream);
        loop.castShadow = true;
        D.add(loop);
        label(2.3, 0.5, (c, w, h, l) => plate(c, w, h, "#f7f2e6", "#2c2c2a", tr(l, "127.0.0.1 only", "yalnız 127.0.0.1"), { mono: true, scale: 0.46, border: "#2c2c2a" }), D, 2.9, 0.15, 6.3, 400).rotation.x = -Math.PI / 2;
        addAnim(8, (t) => {
            f.armR.rotation.x = -0.6 + Math.sin(t * 2.2) * 0.4;
            f.head.rotation.y = Math.sin(t * 0.8) * 0.3;
            mbk.forEach((b, k) => {
                const u = (t * 0.1 + k / 3) % 1;
                b.position.set(lerp(-3.8, 3.8, u), 0.95, 0.9);
            });
        });
    }
    /* ================================================================ */
    /* 9  plug it in                                                      */
    /* ================================================================ */
    {
        const g = st[9];
        // crate with lid
        const crate = new THREE.Group();
        crate.position.set(2.0, BELT_Y, 0);
        g.add(crate);
        rb(2.6, 1.6, 2.2, M.brown, crate, 0, 0.8, 0, 0.12);
        rb(2.7, 0.14, 2.3, M.graphite, crate, 0, 1.0, 0, 0.04);
        rb(2.7, 0.14, 2.3, M.graphite, crate, 0, 0.35, 0, 0.04);
        const lid = new THREE.Group();
        lid.position.set(0, 1.62, -1.1);
        crate.add(lid);
        rb(2.8, 0.14, 2.3, M.brown, lid, 0, 0, 1.1, 0.04);
        label(2.2, 0.8, (c, w, h) => plate(c, w, h, "#f7f2e6", "#2c2c2a", "AIOS", { scale: 0.72, border: "#2c2c2a" }), crate, 0, 0.8, 1.12);
        // stamp press waiting
        for (const x of [-0.6, 4.6])
            rb(0.5, 3.2, 0.5, M.green, g, x, 1.6, -1.5, 0.08);
        rb(5.8, 0.6, 0.8, M.green, g, 2.0, 3.4, -1.5, 0.1);
        rb(0.8, 0.5, 1.8, M.green, g, 2.0, 3.4, -0.7, 0.08);
        const ps = cyl(0.3, 0.3, 1.2, M.steel, g, 2.0, 2.9, -0.2, 16);
        cyl(0.6, 0.6, 0.22, M.red, ps, 0, -0.7, 0, 20);
        // tag flags
        sign(g, 3.6, 0.8, -5.2, 5.4, -6.4, (l) => tr(l, "OPEN SOURCE / MIT", "AÇIK KAYNAK / MIT"), "#e4571b", "#f7f2e6", { scale: 0.52 });
        sign(g, 3.6, 0.8, 9.2, 5.4, -6.4, (l) => tr(l, "NO API KEYS", "API ANAHTARI YOK"), "#2f6b4f", "#f7f2e6", { scale: 0.52 });
        // a few blocks done, queued
        for (let k = 0; k < 3; k++) {
            const b = new THREE.Mesh(blockGeo, [M.orange, M.ochre, M.cream][k]);
            b.position.set(-9 + k * 2, BELT_Y + 0.37, 0);
            b.castShadow = true;
            g.add(b);
        }
        addAnim(9, (t) => {
            const u = (t % 6) / 6;
            lid.rotation.x = -0.9 + smooth(0.55, 0.8, u) * 0.9 - smooth(0.95, 1, u) * 0.9;
            ps.position.y = 3.2 - smooth(0.6, 0.72, u) * 1.4 + smooth(0.74, 0.9, u) * 1.4;
        });
    }
    /* ================================================================ */
    /* camera rig                                                         */
    /* ================================================================ */
    // [px, py, pz] offsets and [tx, ty, tz] targets relative to station x
    const camP = [
        [0.5, 3.6, 7.2],
        [3.5, 3.7, 9.5],
        [1.5, 8.2, 11.5],
        [-1, 7.2, 12],
        [0, 7.6, 13.5],
        [3, 4.4, 9],
        [-1, 4.6, 10.5],
        [-0.5, 7.5, 12],
        [-0.5, 13.5, 13],
        [3.5, 4.6, 10],
    ];
    const camT = [
        [1, 1.1, 0],
        [1.5, 2.3, -1.2],
        [1.5, 1.5, 0],
        [0, 1.8, 0],
        [0, 1.2, 0.5],
        [1.4, 1.9, 0.6],
        [1, 1.8, 0.5],
        [0, 1.3, 0],
        [-0.5, 0, 0.5],
        [1.5, 1.2, 0],
    ];
    const posCurve = new THREE.CatmullRomCurve3(camP.map((p, i) => new THREE.Vector3(i * SP + p[0], p[1], p[2])), false, "centripetal");
    const tgtCurve = new THREE.CatmullRomCurve3(camT.map((p, i) => new THREE.Vector3(i * SP + p[0], p[1], p[2])), false, "centripetal");
    const vPos = new THREE.Vector3();
    const vTgt = new THREE.Vector3();
    let frac = 0;
    let fracT = 0;
    let compact = false;
    let zoomK = 1;
    let active = true;
    let clockT = 0;
    let last = performance.now();
    let raf = 0;
    let width = 1;
    let height = 1;
    function place() {
        const f = reduced ? Math.round(frac) : frac;
        const u = clamp01(f / (N - 1));
        posCurve.getPoint(u, vPos);
        tgtCurve.getPoint(u, vTgt);
        if (zoomK !== 1) {
            vPos.sub(vTgt).multiplyScalar(zoomK).add(vTgt);
        }
        camera.position.copy(vPos);
        camera.lookAt(vTgt);
        sun.target.position.copy(vTgt);
        sun.position.set(vTgt.x - 8, vTgt.y + 17, vTgt.z + 10);
        sun.target.updateMatrixWorld();
        for (let i = 0; i < N; i++)
            st[i].visible = Math.abs(i - f) < 2.55;
    }
    function frame(now) {
        raf = 0;
        if (!active)
            return;
        const dt = Math.min(0.1, (now - last) / 1000);
        last = now;
        clockT += dt;
        frac += (fracT - frac) * (1 - Math.exp(-dt * 8));
        if (Math.abs(fracT - frac) < 0.0005)
            frac = fracT;
        const bo = (clockT * 1.1) % 1;
        for (const b of beltTexes)
            b.tex.offset.x = -bo * b.dir;
        place();
        for (let i = 0; i < N; i++)
            if (st[i].visible)
                anim[i](clockT);
        renderer.render(scene, camera);
        raf = requestAnimationFrame(frame);
    }
    function renderStatic() {
        place();
        for (let i = 0; i < N; i++)
            if (st[i].visible)
                anim[i](poster[i]);
        renderer.render(scene, camera);
    }
    const api = {
        setFrac(f) {
            fracT = Math.min(N - 1, Math.max(0, f));
            if (reduced || !active) {
                frac = fracT;
                renderStatic();
            }
        },
        setLang(l) {
            lang = l;
            labels.forEach(paint);
            if (reduced)
                renderStatic();
        },
        resize(c) {
            compact = c;
            const rect = canvas.getBoundingClientRect();
            width = Math.max(1, Math.round(rect.width));
            height = Math.max(1, Math.round(rect.height));
            renderer.setSize(width, height, false);
            const aspect = width / height;
            camera.aspect = aspect;
            camera.fov = aspect < 1.2 ? 46 : 36;
            zoomK = (aspect < 1.6 ? 1.0 + (1.6 - Math.max(aspect, 0.6)) * 0.55 : 1) * (compact ? 1.55 : 2.15);
            if (compact)
                camera.clearViewOffset();
            else
                camera.setViewOffset(width, height, -width * 0.15, 0, width, height);
            camera.updateProjectionMatrix();
            if (reduced || !active)
                renderStatic();
        },
        setActive(a) {
            active = a;
            if (a && !reduced && !raf) {
                last = performance.now();
                raf = requestAnimationFrame(frame);
            }
            if (!a && raf) {
                cancelAnimationFrame(raf);
                raf = 0;
            }
        },
        renderOnce() {
            renderStatic();
        },
        dispose() {
            if (raf)
                cancelAnimationFrame(raf);
            scene.traverse((o) => {
                const m = o;
                if (m.geometry)
                    m.geometry.dispose();
            });
            labels.forEach((l) => l.tex.dispose());
            renderer.dispose();
        },
    };
    return api;
}
