// Ink line art, drawn by a moving pen. Every stroke is a LineSegments2 whose
// instanceCount is the pen position; scrolling moves the pen. At four moments
// the drawing hands over to the real product: a window outline is drawn, then
// the actual screenshot fades in inside it and a red pen marks the part that
// matters. Orthographic, flat colour, no lights.
import {
  Mesh, MeshBasicMaterial, OrthographicCamera, PlaneGeometry, Scene, SRGBColorSpace, Texture, TextureLoader, Vector3, WebGLRenderer,
} from "three";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";

const INK = 0x1a1713;
const RED = 0xc4301a;

type V3 = [number, number, number];

// ---------- deterministic hand ----------
let seed = 20261216;
function rnd(): number {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const jit = (a: number): number => (rnd() - 0.5) * 2 * a;
const clamp01 = (x: number): number => (x < 0 ? 0 : x > 1 ? 1 : x);
const smooth = (x: number): number => { const t = clamp01(x); return t * t * (3 - 2 * t); };

function seg(o: number[], a: V3, b: V3): void { o.push(a[0], a[1], a[2], b[0], b[1], b[2]); }

function line(o: number[], a: V3, b: V3, j = 0.014): void {
  const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
  const n = Math.max(1, Math.ceil(len / 0.55));
  let prev = a;
  for (let i = 1; i <= n; i++) {
    const t = i / n;
    const p: V3 = i === n ? b : [a[0] + (b[0] - a[0]) * t + jit(j), a[1] + (b[1] - a[1]) * t + jit(j), 0];
    seg(o, prev, p);
    prev = p;
  }
}
function path(o: number[], pts: V3[], j = 0.014): void {
  for (let i = 1; i < pts.length; i++) line(o, pts[i - 1]!, pts[i]!, j);
}
function poly(o: number[], pts: V3[]): void {
  for (let i = 1; i < pts.length; i++) seg(o, pts[i - 1]!, pts[i]!);
}
function ring(o: number[], cx: number, cy: number, r: number, n = 34): void {
  const a0 = rnd() * 6.283;
  const m = Math.round(n * 1.07);
  let prev: V3 | null = null;
  for (let i = 0; i <= m; i++) {
    const a = a0 + (i / n) * 6.283;
    const rr = r * (1 + 0.025 * (i / n)) + jit(0.01);
    const p: V3 = [cx + Math.cos(a) * rr, cy + Math.sin(a) * rr, 0];
    if (prev) seg(o, prev, p);
    prev = p;
  }
}
/** a loose pen loop around a box, overshooting where it started */
function loop(o: number[], cx: number, cy: number, rx: number, ry: number, n = 46): void {
  const pts: V3[] = [];
  const a0 = -2.4;
  for (let i = 0; i <= n; i++) {
    const u = i / n;
    const a = a0 + u * 6.283 * 1.12;
    const k = 1 + 0.05 * u + 0.012 * Math.sin(u * 11);
    pts.push([cx + Math.sign(Math.cos(a)) * Math.pow(Math.abs(Math.cos(a)), 0.62) * rx * k + jit(0.012), cy + Math.sign(Math.sin(a)) * Math.pow(Math.abs(Math.sin(a)), 0.62) * ry * k + jit(0.012), 0]);
  }
  poly(o, pts);
}
function rect(o: number[], x0: number, y0: number, x1: number, y1: number, e = 0.05): void {
  line(o, [x0 - e, y1, 0], [x1 + e, y1 + jit(0.02), 0]);
  line(o, [x1, y1 + e, 0], [x1 + jit(0.02), y0 - e, 0]);
  line(o, [x1 + e, y0, 0], [x0 - e, y0 + jit(0.02), 0]);
  line(o, [x0, y0 - e, 0], [x0 + jit(0.02), y1 + e, 0]);
}
function bez(p0: V3, p1: V3, p2: V3, p3: V3, n: number): V3[] {
  const r: V3[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n, u = 1 - t;
    const a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
    r.push([a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1], 0]);
  }
  return r;
}
interface Edge { c: [V3, V3, V3, V3]; }
function bezAt(e: Edge, t: number): [V3, V3] {
  const [p0, p1, p2, p3] = e.c;
  const u = 1 - t;
  const pt: V3 = [0, 0, 0];
  const d: V3 = [0, 0, 0];
  for (let k = 0; k < 2; k++) {
    pt[k] = u * u * u * p0[k]! + 3 * u * u * t * p1[k]! + 3 * u * t * t * p2[k]! + t * t * t * p3[k]!;
    d[k] = 3 * u * u * (p1[k]! - p0[k]!) + 6 * u * t * (p2[k]! - p1[k]!) + 3 * t * t * (p3[k]! - p2[k]!);
  }
  return [pt, d];
}

// ---------- the drawing ----------
const N = {
  you: [0, 8.8], M: [0, 6.2], B: [-3.2, 3.4], C: [0, 3.4], D: [3.2, 3.4], E: [-1.6, 0.6], F: [1.6, 0.6], G: [0, -2.4],
} as const;
type NK = keyof typeof N;

function mkEdge(a: NK, b: NK, ra: number, rb: number): Edge {
  const [x1, y1] = N[a], [x2, y2] = N[b];
  const s: V3 = [x1, y1 - ra, 0], e: V3 = [x2, y2 + rb, 0];
  const k = (s[1] - e[1]) * 0.45;
  return { c: [s, [s[0], s[1] - k, 0], [e[0], e[1] + k, 0], e] };
}
function drawEdge(o: number[], e: Edge): void {
  const pts = bez(e.c[0], e.c[1], e.c[2], e.c[3], 22);
  for (let i = 1; i < pts.length - 1; i++) pts[i]![0] += jit(0.012);
  poly(o, pts);
  const [, d] = bezAt(e, 1);
  const L = Math.hypot(d[0], d[1]) || 1;
  const dx = d[0] / L, dy = d[1] / L, end = e.c[3];
  for (const s of [-1, 1]) {
    const ang = s * 0.45;
    const ca = Math.cos(ang), sa = Math.sin(ang);
    seg(o, end, [end[0] - 0.3 * (dx * ca - dy * sa), end[1] - 0.3 * (dx * sa + dy * ca), 0]);
  }
}

class Stroke {
  readonly mesh: LineSegments2;
  readonly n: number;
  private last = -1;
  constructor(pos: number[], mat: LineMaterial, order: number) {
    const g = new LineSegmentsGeometry();
    g.setPositions(pos);
    this.n = pos.length / 6;
    this.mesh = new LineSegments2(g, mat);
    this.mesh.frustumCulled = false;
    this.mesh.renderOrder = order;
    if (mat.dashed) this.mesh.computeLineDistances();
    this.set(0);
  }
  set(t: number): void {
    const c = Math.ceil(clamp01(t) * this.n);
    if (c === this.last) return;
    this.last = c;
    (this.mesh.geometry as LineSegmentsGeometry & { instanceCount: number }).instanceCount = c;
    this.mesh.visible = c > 0;
  }
}
interface El { s: Stroke; a: number; b: number; h: number; }

// ---------- windows onto the real app ----------
const SHOT_W = 9.5, SHOT_H = SHOT_W * 0.625;
interface Win {
  name: string; cx: number; cy: number;
  mat: MeshBasicMaterial; mesh: Mesh;
  a: number; b: number;   // image fade window
  h: number;              // hidden once the camera has left
}
/** screenshot pixel (1600x1000) to world */
const px = (w: Win, x: number, y: number): [number, number] => [w.cx + (x / 1600 - 0.5) * SHOT_W, w.cy + (0.5 - y / 1000) * SHOT_H];

// camera keyframes in story units: [f, cx, cy, halfW, halfH]
const CAM: number[][] = [
  [0, 0, 3.5, 4.4, 4.4],
  [1.0, 0, 3.5, 4.4, 4.4],
  [1.35, 0, 7.4, 3.6, 2.8],
  [1.5, 0, 7.4, 3.6, 2.8],
  [1.74, 16, 0.5, 5.45, 3.5],
  [2.1, 16, 0.5, 5.45, 3.5],
  [2.4, 0, 3.1, 4.9, 6.2],
  [3.0, 0, 3.1, 4.9, 6.2],
  [3.5, -0.3, 1.6, 5.6, 5.0],
  [4.0, -0.3, 1.6, 5.6, 5.0],
  [4.5, -0.5, 0.8, 5.6, 4.2],
  [5.0, -0.5, 0.8, 5.6, 4.2],
  [5.4, 0, -1.8, 5.2, 5.4],
  [6.5, 0, -1.8, 5.2, 5.4],
  [6.74, 16, 0.5, 5.45, 3.5],
  [7.1, 16, 0.5, 5.45, 3.5],
  [7.4, 0, -3.5, 5.8, 6.3],
  [7.6, 0, -3.5, 5.8, 6.3],
  [7.8, 16, 0.5, 5.45, 3.5],
  [8.1, 16, 0.5, 5.45, 3.5],
  [8.35, 0, 1.0, 6.6, 9.5],
  [8.55, 0, 1.0, 6.6, 9.5],
  [8.74, 16, 0.5, 5.45, 3.5],
  [9.05, 16, 0.5, 5.45, 3.5],
  [9.4, 0, 1.0, 6.6, 9.5],
  [10, 0, 1.0, 6.6, 9.5],
];

export interface Tag { el: HTMLElement; x: number; y: number; from: number; to: number; op: number; }

export class Drawing {
  private renderer: WebGLRenderer;
  private scene = new Scene();
  private cam = new OrthographicCamera(-1, 1, 1, -1, 0.1, 50);
  private mats: LineMaterial[] = [];
  private els: El[] = [];
  private wins: Win[] = [];
  private scribbleMat: LineMaterial;
  private fillMat: MeshBasicMaterial;
  private fill: Mesh;
  private tags: Tag[];
  private textures: Texture[] = [];
  private loader = new TextureLoader();
  private W = 1; private H = 1;
  private v = new Vector3();
  private disposed = false;
  private lang = "en";

  constructor(canvas: HTMLCanvasElement, tagEls: HTMLElement[], lang: string) {
    this.lang = lang;
    this.renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    this.renderer.setClearColor(0x000000, 0);
    this.cam.position.set(0, 0, 10);

    const mk = (color: number, w: number, dashed = false): LineMaterial => {
      const m = new LineMaterial({ color, linewidth: w, transparent: true, depthTest: false, depthWrite: false, dashed, dashSize: 0.2, gapSize: 0.15 });
      this.mats.push(m);
      return m;
    };
    const ink = mk(INK, 1.7), thin = mk(INK, 1.0), heavy = mk(INK, 3.2), frame = mk(INK, 2.2);
    const red = mk(RED, 2.4), redHeavy = mk(RED, 3.2);
    const dash = mk(INK, 1.3, true);
    this.scribbleMat = mk(INK, 1.4);

    let order = 10;
    const add = (pos: number[], mat: LineMaterial, a: number, b: number, h = Infinity): void => {
      const s = new Stroke(pos, mat, order++);
      this.scene.add(s.mesh);
      this.els.push({ s, a, b, h });
    };

    // ---- 0 scribble
    {
      const o: number[] = [];
      const pts: V3[] = [];
      for (let i = 0; i <= 380; i++) {
        const u = i / 380;
        pts.push([
          3.2 * Math.sin(7.3 * u * 3.1 + 1) * Math.cos(2.4 * u * 3.1) + 0.45 * Math.sin(41 * u) + jit(0.05),
          3.4 + 3.1 * Math.cos(5.1 * u * 3.1) * Math.sin(3.3 * u * 3.1 + 0.5) + 0.45 * Math.cos(37 * u) + jit(0.05),
          0,
        ]);
      }
      poly(o, pts);
      add(o, this.scribbleMat, 0.0, 0.6);
    }
    // ---- 1 you -> main
    {
      const o: number[] = [];
      rect(o, -0.25, 8.55, 0.25, 9.05, 0.04);
      line(o, [0, 8.5, 0], [0, 6.95, 0]);
      add(o, ink, 1.0, 1.3);
      const m: number[] = [];
      ring(m, N.M[0], N.M[1], 0.72, 40);
      ring(m, N.M[0], N.M[1], 0.55, 34);
      add(m, ink, 1.2, 1.45);
    }
    // ---- 1b window: ide
    this.addWindow("ide", 16, 0.5, 1.55, 1.8, 1.72, 1.88, 2.3, add, frame, thin);
    {
      const w = this.wins[0]!;
      const [x0, y0] = px(w, 1150, 322), [x1, y1] = px(w, 1585, 284);
      const o: number[] = [];
      loop(o, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 0.12, (y1 - y0) / 2 + 0.22);
      add(o, red, 1.86, 1.95, 2.3);
    }
    // ---- 2 DAG, in drawing order
    const E: Record<string, Edge> = {
      MB: mkEdge("M", "B", 0.72, 0.5), MC: mkEdge("M", "C", 0.72, 0.5), MD: mkEdge("M", "D", 0.72, 0.5),
      BE: mkEdge("B", "E", 0.5, 0.5), CE: mkEdge("C", "E", 0.5, 0.5), CF: mkEdge("C", "F", 0.5, 0.5), DF: mkEdge("D", "F", 0.5, 0.5),
      EG: mkEdge("E", "G", 0.5, 0.45), FG: mkEdge("F", "G", 0.5, 0.45),
    };
    {
      const o: number[] = [];
      const rg = (k: NK): void => ring(o, N[k][0], N[k][1], 0.5, 30);
      drawEdge(o, E.MB!); rg("B");
      drawEdge(o, E.MC!); rg("C");
      drawEdge(o, E.MD!); rg("D");
      drawEdge(o, E.BE!); drawEdge(o, E.CE!); rg("E");
      drawEdge(o, E.CF!); drawEdge(o, E.DF!); rg("F");
      drawEdge(o, E.EG!); drawEdge(o, E.FG!);
      rect(o, N.G[0] - 0.45, N.G[1] - 0.45, N.G[0] + 0.45, N.G[1] + 0.45, 0.05);
      add(o, ink, 2.25, 2.95);
    }
    // ---- 3 worktree boxes, oblique, with hatching on the visible faces
    {
      const o: number[] = [], h: number[] = [];
      const w = 1.1, hh = 0.85, dx = 0.42, dy = 0.34;
      for (const k of ["B", "C", "D", "E", "F"] as NK[]) {
        const [x, y] = N[k];
        rect(o, x - w, y - hh, x + w, y + hh, 0.04);
        line(o, [x - w, y + hh, 0], [x - w + dx, y + hh + dy, 0], 0.006);
        line(o, [x + w, y + hh, 0], [x + w + dx, y + hh + dy, 0], 0.006);
        line(o, [x + w, y - hh, 0], [x + w + dx, y - hh + dy, 0], 0.006);
        line(o, [x - w + dx, y + hh + dy, 0], [x + w + dx, y + hh + dy, 0], 0.006);
        line(o, [x + w + dx, y + hh + dy, 0], [x + w + dx, y - hh + dy, 0], 0.006);
        for (let t = 0.08; t < 1; t += 0.2) {
          const ty = y - hh + t * 2 * hh;
          line(h, [x + w, ty, 0], [x + w + dx, ty + dy, 0], 0.004);
        }
        for (let t = 0.1; t < 1; t += 0.17) {
          const tx = x - w + t * 2 * w;
          line(h, [tx, y + hh, 0], [tx + dx, y + hh + dy, 0], 0.004);
        }
      }
      add(o, ink, 3.05, 3.75);
      add(h, thin, 3.4, 3.92);
    }
    // ---- 4 gates: tick marks across every hand-off
    {
      const o: number[] = [];
      for (const e of [E.BE!, E.CE!, E.CF!, E.DF!, E.EG!, E.FG!]) {
        [0.34, 0.44, 0.54, 0.64].forEach((t, i) => {
          const [p, d] = bezAt(e, t);
          const L = Math.hypot(d[0], d[1]) || 1;
          const nx = -d[1] / L, ny = d[0] / L;
          const hl = i === 3 ? 0.3 : 0.17;
          line(o, [p[0] - nx * hl, p[1] - ny * hl, 0], [p[0] + nx * hl, p[1] + ny * hl, 0], 0.01);
        });
      }
      add(o, heavy, 4.1, 4.85);
    }
    // ---- 5 verifier: red pen circles node E and flicks out to the margin
    {
      const o: number[] = [], t: number[] = [];
      const pts: V3[] = [];
      const [cx, cy] = N.E;
      const M = 80;
      for (let i = 0; i <= M; i++) {
        const u = i / M;
        const a = -2.3 + u * 6.283 * 1.14;
        const r = 1.62 + 0.2 * u + 0.05 * Math.sin(u * 9) + jit(0.012);
        pts.push([cx + Math.cos(a) * r * 1.08, cy + Math.sin(a) * r * 0.96, 0]);
      }
      poly(o, pts);
      const last = pts[pts.length - 1]!;
      path(t, [last, [last[0] - 1.1, last[1] - 0.05, 0], [-3.7, last[1] - 0.2, 0]], 0.02);
      add(o, red, 5.1, 5.75);
      add(t, red, 5.72, 5.92);
    }
    // ---- 6 merge: heavy retrace into G, drop onto main, red stamp
    {
      const o: number[] = [];
      for (const e of [E.EG!, E.FG!]) poly(o, bez(e.c[0], e.c[1], e.c[2], e.c[3], 22));
      line(o, [0, -2.85, 0], [0, -4.1, 0], 0.01);
      add(o, heavy, 6.0, 6.25);
      const b: number[] = [];
      line(b, [-5, -4.3, 0], [5, -4.3, 0], 0.01);
      for (const x of [-4.2, -2.4, 2.4, 4.2]) ring(b, x, -4.3, 0.13, 14);
      ring(b, 0, -4.3, 0.22, 18);
      add(b, heavy, 6.15, 6.4);
      const s: number[] = [];
      for (const k of [0, 1]) {
        const a = 0.12 + k * 0.03, c = Math.cos(a), si = Math.sin(a), q = 0.98 + k * 0.06;
        const cs: V3[] = ([[-q, -q], [q, -q], [q, q], [-q, q], [-q, -q + 0.1]] as const).map(([x, y]) => [N.G[0] + x * c - y * si, N.G[1] + x * si + y * c, 0]);
        poly(s, cs);
      }
      add(s, redHeavy, 6.3, 6.5);
    }
    // ---- 6b window: run
    this.addWindow("run", 16, 0.5, 6.56, 6.8, 6.72, 6.88, 7.3, add, frame, thin);
    {
      const w = this.wins[1]!;
      const [x0, y0] = px(w, 1027, 201), [x1, y1] = px(w, 1101, 163);
      const o: number[] = [];
      loop(o, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 0.2, (y1 - y0) / 2 + 0.2, 34);
      add(o, red, 6.86, 6.95, 7.3);
    }
    // ---- 7 lab: shadow route, SQLite, drops, a diff, the feedback loop
    {
      const sh: number[] = [];
      for (const e of [E.CE!, E.EG!]) {
        const pts = bez(e.c[0], e.c[1], e.c[2], e.c[3], 22).map((p): V3 => [p[0] - 0.6, p[1], 0]);
        poly(sh, pts);
      }
      add(sh, dash, 7.2, 7.45);
      const cy: number[] = [];
      const cx0 = -3.0, rx = 1.3, ry = 0.3;
      const el = (cyy: number, a0: number, a1: number): void => {
        const pts: V3[] = [];
        for (let i = 0; i <= 28; i++) { const a = a0 + (a1 - a0) * (i / 28); pts.push([cx0 + Math.cos(a) * rx, cyy + Math.sin(a) * ry, 0]); }
        poly(cy, pts);
      };
      el(-5.2, 0, 6.283); el(-6.7, 3.1416, 6.283);
      line(cy, [cx0 - rx, -5.2, 0], [cx0 - rx, -6.7, 0], 0.01); line(cy, [cx0 + rx, -5.2, 0], [cx0 + rx, -6.7, 0], 0.01);
      add(cy, ink, 7.3, 7.5);
      const dr: number[] = [];
      for (const x of [-3.8, -3.0, -2.2]) line(dr, [x, -4.4, 0], [x, -4.95, 0], 0.005);
      add(dr, dash, 7.35, 7.5);
      const di: number[] = [], dred: number[] = [];
      [[-5.1, 3.0, 0], [-5.5, 2.2, 1], [-5.9, 3.1, 0], [-6.3, 2.6, 1], [-6.7, 1.7, 0]].forEach(([y, len, r]) => {
        line(r ? dred : di, [1.5, y!, 0], [1.5 + len!, y!, 0], 0.012);
      });
      line(dred, [0.95, -5.5, 0], [1.2, -5.5, 0], 0.003);
      line(dred, [0.95, -6.3, 0], [1.2, -6.3, 0], 0.003); line(dred, [1.075, -6.175, 0], [1.075, -6.425, 0], 0.003);
      add(di, ink, 7.45, 7.6); add(dred, red, 7.5, 7.62);
      const fb: number[] = [];
      const fp: V3[] = [...bez([-4.3, -5.9, 0], [-5.1, -5.9, 0], [-5.2, -5.2, 0], [-5.2, -4.4, 0], 10), [-5.2, 0, 0], [-5.2, 6.2, 0], ...bez([-5.2, 6.2, 0], [-5.2, 6.2, 0], [-3, 6.2, 0], [-0.95, 6.2, 0], 10)];
      poly(fb, fp);
      seg(fb, [-0.95, 6.2, 0], [-1.3, 6.4, 0]); seg(fb, [-0.95, 6.2, 0], [-1.3, 6.0, 0]);
      add(fb, dash, 7.5, 7.68);
    }
    // ---- 7b window: lab
    this.addWindow("lab", 16, 0.5, 7.66, 7.86, 7.78, 7.9, 8.27, add, frame, thin);
    {
      const w = this.wins[2]!;
      const [x0, y0] = px(w, 373, 156), [x1, y1] = px(w, 1096, 104);
      const o: number[] = [];
      loop(o, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 0.15, (y1 - y0) / 2 + 0.2, 50);
      add(o, red, 7.88, 7.96, 8.27);
    }
    // ---- 8 machine boundary, providers, no keys
    {
      const f: number[] = [];
      rect(f, -5.8, -7.6, 5.8, 9.7, 0.06);
      add(f, frame, 8.1, 8.4);
      const cm: number[] = [];
      for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) {
        const x = sx * 5.8, y = sy === -1 ? -7.6 : 9.7;
        seg(cm, [x + sx * 0.25, y, 0], [x + sx * 0.8, y, 0]);
        seg(cm, [x, y + sy * 0.25, 0], [x, y + sy * 0.8, 0]);
      }
      add(cm, thin, 8.3, 8.45);
      const p: number[] = [];
      path(p, [[0.74, 6.2, 0], [1.7, 6.2, 0], [1.7, 8.2, 0]], 0.006);
      line(p, [1.7, 6.2, 0], [1.7, 5.2, 0], 0.006);
      for (const y of [8.2, 7.2, 6.2, 5.2]) { line(p, [1.7, y, 0], [2.42, y, 0], 0.006); rect(p, 2.45, y - 0.25, 2.95, y + 0.25, 0.03); }
      add(p, ink, 8.25, 8.55);
      const k: number[] = [], ks: number[] = [];
      ring(k, -4.3, 8.1, 0.3, 18);
      line(k, [-4.0, 8.1, 0], [-2.7, 8.1, 0], 0.005);
      line(k, [-3.1, 8.1, 0], [-3.1, 7.8, 0], 0.003); line(k, [-2.8, 8.1, 0], [-2.8, 7.8, 0], 0.003);
      line(ks, [-4.8, 8.7, 0], [-2.5, 7.5, 0], 0.01);
      add(k, ink, 8.4, 8.5); add(ks, redHeavy, 8.45, 8.55);
    }
    // ---- 8b window: settings
    this.addWindow("settings", 16, 0.5, 8.58, 8.78, 8.7, 8.84, 9.3, add, frame, thin);
    {
      const w = this.wins[3]!;
      const [x0, y0] = px(w, 67, 150), [x1, y1] = px(w, 329, 118);
      const o: number[] = [];
      loop(o, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 0.2, (y1 - y0) / 2 + 0.16, 40);
      add(o, red, 8.82, 8.94, 9.3);
    }
    // ---- 9 the button
    this.fillMat = new MeshBasicMaterial({ color: RED, transparent: true, opacity: 0, depthTest: false, depthWrite: false });
    this.fill = new Mesh(new PlaneGeometry(0.62, 0.62), this.fillMat);
    this.fill.position.set(N.G[0], N.G[1], 0);
    this.fill.renderOrder = 99;
    this.fill.visible = false;
    this.scene.add(this.fill);

    this.tags = tagEls.map((el) => {
      const [x, y] = el.dataset.pos!.split(",").map(Number) as [number, number];
      return { el, x, y, from: Number(el.dataset.from), to: Number(el.dataset.to), op: -1 };
    });
    this.loadShots();
  }

  private addWindow(name: string, cx: number, cy: number, oa: number, ob: number, ia: number, ib: number, leave: number,
    add: (pos: number[], mat: LineMaterial, a: number, b: number, h?: number) => void, frame: LineMaterial, thin: LineMaterial): void {
    const hw = SHOT_W / 2 + 0.1, hh = SHOT_H / 2 + 0.1;
    const o: number[] = [], h: number[] = [];
    rect(o, cx - hw, cy - hh, cx + hw, cy + hh, 0.05);
    // title bar rule + three pen dots, then a hatched shadow on the right and bottom edges
    for (let t = 0.15; t < 2 * hh - 0.1; t += 0.3) line(h, [cx + hw + 0.05, cy + hh - t, 0], [cx + hw + 0.3, cy + hh - t - 0.25, 0], 0.004);
    for (let t = 0.3; t < 2 * hw - 0.1; t += 0.3) line(h, [cx - hw + t, cy - hh - 0.05, 0], [cx - hw + t + 0.25, cy - hh - 0.3, 0], 0.004);
    add(o, frame, oa, ob, leave);
    add(h, thin, oa + 0.08, ob + 0.04, leave);

    const mat = new MeshBasicMaterial({ transparent: true, opacity: 0, depthTest: false, depthWrite: false });
    const mesh = new Mesh(new PlaneGeometry(SHOT_W, SHOT_H), mat);
    mesh.position.set(cx, cy, 0);
    mesh.renderOrder = 5;
    mesh.visible = false;
    this.scene.add(mesh);
    this.wins.push({ name, cx, cy, mat, mesh, a: ia, b: ib, h: leave });
  }

  private loadShots(): void {
    const suffix = this.lang === "tr" ? "-tr" : "";
    const aniso = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    for (const w of this.wins) {
      this.loader.load(`./img/${w.name}${suffix}.png`, (t) => {
        if (this.disposed) { t.dispose(); return; }
        t.colorSpace = SRGBColorSpace;
        t.anisotropy = aniso;
        const old = w.mat.map;
        w.mat.map = t;
        w.mat.needsUpdate = true;
        this.textures.push(t);
        if (old) { old.dispose(); this.textures = this.textures.filter((x) => x !== old); }
        this.onTexture?.();
      });
    }
  }
  onTexture: (() => void) | null = null;

  setLang(lang: string): void {
    if (lang === this.lang) return;
    this.lang = lang;
    this.loadShots();
  }

  resize(w: number, h: number, dpr: number): void {
    this.W = Math.max(1, w); this.H = Math.max(1, h);
    this.renderer.setPixelRatio(dpr);
    this.renderer.setSize(this.W, this.H, false);
    for (const m of this.mats) m.resolution.set(this.W, this.H);
  }

  /** f: story position (chapter units); strokes, windows and camera all derive from it. */
  update(f: number): void {
    for (const e of this.els) e.s.set(f > e.h ? 0 : (f - e.a) / (e.b - e.a));
    for (const w of this.wins) {
      const o = smooth((f - w.a) / (w.b - w.a));
      w.mat.opacity = w.mat.map ? o : 0;
      w.mesh.visible = o > 0 && f < w.h && !!w.mat.map;
    }
    this.scribbleMat.opacity = 1 - smooth((f - 0.95) / 0.4);
    const bt = clamp01((f - 9.2) / 0.3);
    this.fillMat.opacity = bt;
    this.fill.visible = bt > 0;

    let i = 0;
    while (i < CAM.length - 2 && CAM[i + 1]![0]! <= f) i++;
    const A = CAM[i]!, B = CAM[i + 1]!;
    const k = smooth((f - A[0]!) / Math.max(1e-6, B[0]! - A[0]!));
    const g = (n: number): number => A[n]! + (B[n]! - A[n]!) * k;
    const asp = this.W / this.H;
    const halfH = Math.max(g(4), g(3) / asp);
    const c = this.cam;
    c.left = -halfH * asp; c.right = halfH * asp; c.top = halfH; c.bottom = -halfH;
    c.position.set(g(1), g(2), 10);
    c.updateProjectionMatrix();
    c.updateMatrixWorld();
    this.layoutTags(f);
  }

  private layoutTags(f: number): void {
    const hw = this.W / 2, hh = this.H / 2;
    for (const t of this.tags) {
      const op = Math.round(clamp01((f - t.from) / 0.1) * clamp01((t.to - f) / 0.1) * 10) / 10;
      if (op !== t.op) { t.op = op; t.el.style.opacity = String(op); }
      if (op === 0) continue;
      this.v.set(t.x, t.y, 0).project(this.cam);
      t.el.style.transform = `translate(${Math.round(this.v.x * hw + hw)}px,${Math.round(hh - this.v.y * hh)}px)`;
    }
  }

  render(): void {
    if (!this.disposed) this.renderer.render(this.scene, this.cam);
  }

  dispose(): void {
    this.disposed = true;
    for (const e of this.els) e.s.mesh.geometry.dispose();
    for (const m of this.mats) m.dispose();
    for (const w of this.wins) { w.mesh.geometry.dispose(); w.mat.dispose(); }
    for (const t of this.textures) t.dispose();
    this.fill.geometry.dispose();
    this.fillMat.dispose();
    this.renderer.dispose();
  }
}
