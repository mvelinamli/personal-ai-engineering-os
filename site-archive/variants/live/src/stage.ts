import {
  Group, Mesh, MeshBasicMaterial, PerspectiveCamera, Scene, SphereGeometry, Vector3, WebGLRenderer,
} from "three";
import { CSS3DObject, CSS3DRenderer } from "three/examples/jsm/renderers/CSS3DRenderer.js";
import { Line2 } from "three/examples/jsm/lines/Line2.js";
import { LineGeometry } from "three/examples/jsm/lines/LineGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";

export const N = 8;
const GAP = 660;
const FOV = 40;
const ROT = -0.09;
const COS = Math.cos(ROT), SIN = Math.sin(ROT);
const SEG = 28;
const X = Array.from({ length: N }, (_, i) => i * GAP);
const Y = [0, 18, -14, 12, -10, 16, -12, 8];
const Z = [0, -70, -20, -90, -30, -80, -20, -60];

const AMBER = 0xf5a524;
const GREEN = 0x34c27a;
const BASE = 0x2c2c33;

const clamp = (v: number, a = 0, b = 1): number => Math.min(b, Math.max(a, v));
const ss = (a: number, b: number, v: number): number => { const t = clamp((v - a) / (b - a)); return t * t * (3 - 2 * t); };
const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

export interface Stage {
  /** Target scroll progress 0..1. */
  setProgress(p: number): void;
  setActive(on: boolean): void;
  resize(): void;
  relayout(): void;
  dispose(): void;
  hasGL: boolean;
}

interface Anchor { card: number; el: string; side: "l" | "r"; }
interface Conn {
  from: Anchor; to: Anchor; target: number; spread: number;
  pts: Float32Array; base: Line2 | null; lit: Line2 | null; dot: Mesh | null; tone: number;
}

interface Opts {
  host: HTMLElement;
  canvas: HTMLCanvasElement;
  stage: HTMLElement;
  cards: HTMLElement[];
  onCp(cp: number, camIdx: number): void;
}

function rel(el: HTMLElement, card: HTMLElement): { x: number; y: number; w: number; h: number } {
  let x = 0, y = 0;
  let e: HTMLElement | null = el;
  while (e && e !== card) { x += e.offsetLeft; y += e.offsetTop; e = e.offsetParent as HTMLElement | null; }
  return { x, y, w: el.offsetWidth, h: el.offsetHeight };
}

const SPECS: Omit<Conn, "pts" | "base" | "lit" | "dot" | "tone">[] = [
  { from: { card: 0, el: ".msg.state", side: "r" }, to: { card: 1, el: ".dag", side: "l" }, target: 1, spread: 0 },
  { from: { card: 1, el: '[data-n="t1"]', side: "r" }, to: { card: 2, el: '[data-r="t1"]', side: "l" }, target: 2, spread: 0 },
  { from: { card: 1, el: '[data-n="t2"]', side: "r" }, to: { card: 2, el: '[data-r="t2"]', side: "l" }, target: 2, spread: 0 },
  { from: { card: 1, el: '[data-n="t3"]', side: "r" }, to: { card: 2, el: '[data-r="t3"]', side: "l" }, target: 2, spread: 0 },
  { from: { card: 2, el: '[data-r="t1"]', side: "r" }, to: { card: 3, el: ".checks", side: "l" }, target: 3, spread: -14 },
  { from: { card: 2, el: '[data-r="t2"]', side: "r" }, to: { card: 3, el: ".checks", side: "l" }, target: 3, spread: 0 },
  { from: { card: 2, el: '[data-r="t3"]', side: "r" }, to: { card: 3, el: ".checks", side: "l" }, target: 3, spread: 14 },
  { from: { card: 3, el: ".checks", side: "r" }, to: { card: 4, el: ".kv", side: "l" }, target: 4, spread: 0 },
  { from: { card: 4, el: ".kv", side: "r" }, to: { card: 5, el: ".facts-l", side: "l" }, target: 5, spread: 0 },
  { from: { card: 5, el: ".facts-l", side: "r" }, to: { card: 6, el: ".tbl", side: "l" }, target: 6, spread: 0 },
  { from: { card: 6, el: ".tbl", side: "r" }, to: { card: 7, el: ".conn", side: "l" }, target: 7, spread: 0 },
];

export function createStage(o: Opts): Stage | null {
  const camera = new PerspectiveCamera(FOV, 1, 10, 9000);
  const cssScene = new Scene();
  const css = new CSS3DRenderer();
  const dom = css.domElement;
  dom.style.position = "absolute";
  dom.style.inset = "0";
  o.host.appendChild(dom);

  // WebGL layer for connectors. If it is unavailable the cards still work without lines.
  let gl: WebGLRenderer | null = null;
  const glScene = new Scene();
  try {
    gl = new WebGLRenderer({ canvas: o.canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    gl.setClearColor(0x000000, 0);
  } catch { gl = null; }

  const objs: CSS3DObject[] = [];
  const homes: { parent: Node; next: Node | null }[] = [];
  const veils: HTMLElement[] = [];
  const lastVeil: number[] = [];
  const lastOp: number[] = [];
  o.cards.forEach((c, i) => {
    homes.push({ parent: c.parentNode!, next: c.nextSibling });
    const obj = new CSS3DObject(c);
    obj.position.set(X[i]!, Y[i]!, Z[i]!);
    obj.rotation.y = ROT;
    cssScene.add(obj);
    objs.push(obj);
    veils.push(c.querySelector<HTMLElement>(".veil")!);
    lastVeil.push(-1);
    lastOp.push(-1);
  });

  const geoDot = new SphereGeometry(4.5, 12, 8);
  const matDot = new MeshBasicMaterial({ color: AMBER });
  const mats: LineMaterial[] = [];
  const conns: Conn[] = SPECS.map((s) => ({ ...s, pts: new Float32Array((SEG + 1) * 3), base: null, lit: null, dot: null, tone: -1 }));
  const root = new Group();
  glScene.add(root);

  if (gl) {
    for (const c of conns) {
      const mb = new LineMaterial({ color: BASE, linewidth: 1.5 });
      const ml = new LineMaterial({ color: AMBER, linewidth: 2.2 });
      mats.push(mb, ml);
      c.base = new Line2(new LineGeometry(), mb);
      c.lit = new Line2(new LineGeometry(), ml);
      c.base.frustumCulled = false;
      c.lit.frustumCulled = false;
      c.lit.visible = false;
      c.dot = new Mesh(geoDot, matDot);
      c.dot.visible = false;
      root.add(c.base, c.lit, c.dot);
    }
  }

  const sizes: { w: number; h: number }[] = [];
  let W = 1, H = 1, zoom = 1, shiftW = 0, dist = 1000;

  function anchorPt(a: Anchor, out: Vector3, dy: number): void {
    const card = o.cards[a.card]!;
    const sz = sizes[a.card]!;
    const r = rel(card.querySelector<HTMLElement>(a.el)!, card);
    const ly = r.y + r.h / 2;
    const hx = a.side === "r" ? sz.w / 2 : -sz.w / 2;
    out.set(X[a.card]! + hx * COS, Y[a.card]! - (ly - sz.h / 2) + dy, Z[a.card]! - hx * SIN);
  }

  const p0 = new Vector3(), p3 = new Vector3(), tmp = new Vector3();
  function buildLines(): void {
    sizes.length = 0;
    for (const c of o.cards) sizes.push({ w: c.offsetWidth, h: c.offsetHeight });
    if (!gl) return;
    for (const c of conns) {
      anchorPt(c.from, p0, 0);
      anchorPt(c.to, p3, c.spread);
      const dx = p3.x - p0.x;
      const x1 = p0.x + dx * 0.45, x2 = p3.x - dx * 0.45;
      for (let i = 0; i <= SEG; i++) {
        const t = i / SEG, u = 1 - t;
        const b0 = u * u * u, b1 = 3 * u * u * t, b2 = 3 * u * t * t, b3 = t * t * t;
        c.pts[i * 3] = b0 * p0.x + b1 * x1 + b2 * x2 + b3 * p3.x;
        c.pts[i * 3 + 1] = b0 * p0.y + b1 * p0.y + b2 * p3.y + b3 * p3.y;
        c.pts[i * 3 + 2] = b0 * p0.z + b1 * p0.z + b2 * p3.z + b3 * p3.z;
      }
      c.base!.geometry.setPositions(c.pts);
      c.lit!.geometry.setPositions(c.pts);
    }
  }

  function resize(): void {
    W = o.stage.clientWidth; H = o.stage.clientHeight;
    zoom = clamp(Math.min(W / 1300, H / 700), 0.78, 1.25);
    shiftW = (0.15 * W) / zoom;
    camera.aspect = W / H;
    camera.updateProjectionMatrix();
    dist = (H / 2) / Math.tan((FOV * Math.PI) / 360) / zoom;
    css.setSize(W, H);
    if (gl) {
      gl.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      gl.setSize(W, H, false);
      for (const m of mats) m.resolution.set(W, H);
    }
    dirty = true; schedule();
  }

  // ---- state ----
  let target = 0, cp = 0, active = false, dirty = true, raf = 0, last = 0, disposed = false;

  function apply(): void {
    const idx = Math.min(N - 1, Math.floor(cp));
    const f = Math.min(1, cp - idx);
    const b = idx < N - 1 ? ss(0.68, 1, f) : 0;
    const camIdx = idx + b;
    const ax = lerp(X[idx]!, X[Math.min(N - 1, idx + 1)]!, b);
    const ay = lerp(Y[idx]!, Y[Math.min(N - 1, idx + 1)]!, b);
    const az = lerp(Z[idx]!, Z[Math.min(N - 1, idx + 1)]!, b);
    const drift = (f - 0.4) * (1 - b) * 30;
    camera.position.set(ax - shiftW + drift, ay * 0.5 + Math.sin(b * Math.PI) * 18, dist + az - f * (1 - b) * 40);
    camera.rotation.set(0, -0.03 - 0.13 * Math.sin(b * Math.PI), 0);
    camera.updateMatrixWorld();

    for (let i = 0; i < N; i++) {
      const a = i === 0 ? 1 : ss(i - 0.62, i - 0.1, cp);
      const o3 = objs[i]!;
      o3.position.set(X[i]!, Y[i]! - (1 - a) * 70, Z[i]! - (1 - a) * 320);
      const gone = i < camIdx ? 1 - ss(0, 0.2, camIdx - i) : 1;
      const near = Math.abs(camIdx - i) < 2.6 && a * gone > 0.01;
      o3.visible = near;
      const op = Math.round(a * gone * 100) / 100;
      if (op !== lastOp[i]) { lastOp[i] = op; o3.element.style.opacity = String(op); }
      const dim = Math.round((1 - clamp(1 - Math.abs(camIdx - i) * 1.15)) * 62) / 100;
      if (dim !== lastVeil[i]) { lastVeil[i] = dim; veils[i]!.style.opacity = String(dim); }
    }

    if (gl) {
      for (const c of conns) {
        const u = ss(c.target - 0.58, c.target - 0.04, cp);
        const lit = c.lit!;
        lit.visible = u > 0.001;
        if (lit.visible) (lit.geometry as unknown as { instanceCount: number }).instanceCount = Math.max(1, Math.round(u * SEG));
        const tone = cp > c.target + 0.55 ? 2 : u > 0.001 ? 1 : 0;
        if (tone !== c.tone) {
          c.tone = tone;
          (lit.material as LineMaterial).color.setHex(tone === 2 ? GREEN : AMBER);
        }
        const d = c.dot!;
        d.visible = u > 0.02 && u < 0.985;
        if (d.visible) {
          const k = Math.min(SEG, Math.floor(u * SEG)) * 3;
          tmp.set(c.pts[k]!, c.pts[k + 1]!, c.pts[k + 2]!);
          d.position.copy(tmp);
        }
      }
      gl.render(glScene, camera);
    }
    css.render(cssScene, camera);
    o.onCp(cp, camIdx);
  }

  function frame(now: number): void {
    raf = 0;
    if (disposed || !active) return;
    const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
    last = now;
    const diff = target - cp;
    if (Math.abs(diff) > 0.0004) { cp += diff * (1 - Math.exp(-dt * 8)); dirty = true; }
    else if (diff !== 0) { cp = target; dirty = true; }
    if (dirty) { dirty = false; apply(); }
    if (Math.abs(target - cp) > 0.0004) schedule(); else last = 0;
  }

  function schedule(): void {
    if (raf || disposed || !active) return;
    raf = requestAnimationFrame(frame);
  }

  const stage: Stage = {
    hasGL: !!gl,
    setProgress(p) { target = clamp(p) * N; schedule(); },
    setActive(on) { active = on; if (on) { dirty = true; schedule(); } else if (raf) { cancelAnimationFrame(raf); raf = 0; last = 0; } },
    resize,
    relayout() { buildLines(); dirty = true; schedule(); },
    dispose() {
      disposed = true;
      if (raf) cancelAnimationFrame(raf);
      o.cards.forEach((c, i) => {
        cssScene.remove(objs[i]!);
        const h = homes[i]!;
        h.parent.insertBefore(c, h.next);
        c.style.opacity = "";
        veils[i]!.style.opacity = "";
      });
      dom.remove();
      for (const c of conns) { c.base?.geometry.dispose(); c.lit?.geometry.dispose(); }
      for (const m of mats) m.dispose();
      geoDot.dispose(); matDot.dispose();
      gl?.dispose();
    },
  };

  // Cards must be laid out (in the DOM at their 3D width) before anchors are measured.
  target = cp = 0;
  resize();
  apply();
  buildLines();
  apply();
  return stage;
}
