// Ink line art: every stroke is a LineSegments2 whose instanceCount is the
// "pen position". Scrolling moves the pen. No lights, no glow, flat colour.
import {
  Group, Mesh, MeshBasicMaterial, OrthographicCamera, PlaneGeometry, Scene, Vector3, WebGLRenderer,
} from "three";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";

const INK = 0x181510;
const RED = 0xc4301a;

type V3 = [number, number, number];

// ---------- deterministic hand ----------
let seed = 20240607;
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
  const len = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
  const n = Math.max(1, Math.ceil(len / 0.55));
  let prev = a;
  for (let i = 1; i <= n; i++) {
    const t = i / n;
    const p: V3 = i === n ? b : [a[0] + (b[0] - a[0]) * t + jit(j), a[1] + (b[1] - a[1]) * t + jit(j), a[2] + (b[2] - a[2]) * t];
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
function ring(o: number[], cx: number, cy: number, r: number, z = 0, n = 34): void {
  const a0 = rnd() * 6.283;
  const m = Math.round(n * 1.07);
  let prev: V3 | null = null;
  for (let i = 0; i <= m; i++) {
    const a = a0 + (i / n) * 6.283;
    const rr = r * (1 + 0.025 * (i / n)) + jit(0.01);
    const p: V3 = [cx + Math.cos(a) * rr, cy + Math.sin(a) * rr, z];
    if (prev) seg(o, prev, p);
    prev = p;
  }
}
function rect(o: number[], x0: number, y0: number, x1: number, y1: number, z = 0, e = 0.05): void {
  line(o, [x0 - e, y1, z], [x1 + e, y1 + jit(0.02), z]);
  line(o, [x1, y1 + e, z], [x1 + jit(0.02), y0 - e, z]);
  line(o, [x1 + e, y0, z], [x0 - e, y0 + jit(0.02), z]);
  line(o, [x0, y0 - e, z], [x0 + jit(0.02), y1 + e, z]);
}
function bez(p0: V3, p1: V3, p2: V3, p3: V3, n: number): V3[] {
  const r: V3[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n, u = 1 - t;
    const a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
    r.push([a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1], a * p0[2] + b * p1[2] + c * p2[2] + d * p3[2]]);
  }
  return r;
}
function bezAt(e: Edge, t: number): [V3, V3] {
  const [p0, p1, p2, p3] = e.c;
  const u = 1 - t;
  const pt: V3 = [0, 0, 0];
  const d: V3 = [0, 0, 0];
  for (let k = 0; k < 3; k++) {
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
interface Edge { a: NK; b: NK; c: [V3, V3, V3, V3]; }

function mkEdge(a: NK, b: NK, ra: number, rb: number): Edge {
  const [x1, y1] = N[a], [x2, y2] = N[b];
  const s: V3 = [x1, y1 - ra, 0], e: V3 = [x2, y2 + rb, 0];
  const k = (s[1] - e[1]) * 0.45;
  return { a, b, c: [s, [s[0], s[1] - k, 0], [e[0], e[1] + k, 0], e] };
}
function drawEdge(o: number[], e: Edge): void {
  const pts = bez(e.c[0], e.c[1], e.c[2], e.c[3], 22);
  for (let i = 0; i < pts.length; i++) if (i > 0 && i < pts.length - 1) { pts[i]![0] += jit(0.012); }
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

interface El { s: Stroke; a: number; b: number; }

// camera keyframes: [cx, cy, halfW, halfH, yaw, pitch]
const KF: number[][] = [
  [0, 3.5, 3.7, 3.6, 0, 0],
  [0, 7.3, 3.3, 2.4, 0, 0],
  [0, 3.1, 4.5, 5.9, 0, 0],
  [0, 2.7, 4.7, 5.8, -0.62, 0.3],
  [-0.3, 1.5, 5.1, 5.0, -0.36, 0.2],
  [-0.5, 0.7, 5.0, 4.2, -0.14, 0.1],
  [0, -1.8, 5.2, 5.4, 0, 0],
  [0, -2.8, 5.6, 6.2, 0.22, 0.14],
  [0, 1.0, 6.5, 9.4, -0.24, 0.2],
  [0, 1.0, 6.5, 9.4, -0.1, 0.08],
];

export interface Tag { el: HTMLElement; x: number; y: number; z: number; from: number; to: number; op: number; }

export class Drawing {
  private renderer: WebGLRenderer;
  private scene = new Scene();
  private world = new Group();
  private cam = new OrthographicCamera(-1, 1, 1, -1, 0.1, 120);
  private mats: LineMaterial[] = [];
  private els: El[] = [];
  private scribbleMat: LineMaterial;
  private fillMat: MeshBasicMaterial;
  private fill: Mesh;
  private tags: Tag[];
  private W = 1; private H = 1;
  private rot = false;
  private v = new Vector3();
  private tgt = new Vector3();
  private disposed = false;

  constructor(canvas: HTMLCanvasElement, tagEls: HTMLElement[]) {
    this.renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    this.renderer.setClearColor(0x000000, 0);
    this.scene.add(this.world);

    const mk = (color: number, w: number, dashed = false): LineMaterial => {
      const m = new LineMaterial({ color, linewidth: w, transparent: true, depthTest: false, depthWrite: false, dashed, dashSize: 0.2, gapSize: 0.15 });
      this.mats.push(m);
      return m;
    };
    const ink = mk(INK, 1.7), thin = mk(INK, 1.0), heavy = mk(INK, 3.4), frame = mk(INK, 2.4);
    const red = mk(RED, 2.4), redHeavy = mk(RED, 3.2);
    const dash = mk(INK, 1.3, true);
    this.scribbleMat = mk(INK, 1.4);

    let order = 1;
    const add = (pos: number[], mat: LineMaterial, a: number, b: number): void => {
      const s = new Stroke(pos, mat, order++);
      this.world.add(s.mesh);
      this.els.push({ s, a, b });
    };

    // 0 scribble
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
      add(o, this.scribbleMat, 0.05, 0.62);
    }
    // 1 you -> main
    {
      const o: number[] = [];
      rect(o, -0.25, 8.55, 0.25, 9.05, 0, 0.04);
      line(o, [0, 8.5, 0], [0, 6.95, 0]);
      add(o, ink, 1.0, 1.35);
      const m: number[] = [];
      ring(m, N.M[0], N.M[1], 0.72, 0, 40);
      ring(m, N.M[0], N.M[1], 0.55, 0, 34);
      add(m, ink, 1.3, 1.65);
    }
    // 2 DAG, in drawing order
    const E: Record<string, Edge> = {
      MB: mkEdge("M", "B", 0.72, 0.5), MC: mkEdge("M", "C", 0.72, 0.5), MD: mkEdge("M", "D", 0.72, 0.5),
      BE: mkEdge("B", "E", 0.5, 0.5), CE: mkEdge("C", "E", 0.5, 0.5), CF: mkEdge("C", "F", 0.5, 0.5), DF: mkEdge("D", "F", 0.5, 0.5),
      EG: mkEdge("E", "G", 0.5, 0.45), FG: mkEdge("F", "G", 0.5, 0.45),
    };
    {
      const o: number[] = [];
      const rg = (k: NK): void => ring(o, N[k][0], N[k][1], 0.5, 0, 30);
      drawEdge(o, E.MB!); rg("B");
      drawEdge(o, E.MC!); rg("C");
      drawEdge(o, E.MD!); rg("D");
      drawEdge(o, E.BE!); drawEdge(o, E.CE!); rg("E");
      drawEdge(o, E.CF!); drawEdge(o, E.DF!); rg("F");
      drawEdge(o, E.EG!); drawEdge(o, E.FG!);
      rect(o, N.G[0] - 0.45, N.G[1] - 0.45, N.G[0] + 0.45, N.G[1] + 0.45, 0, 0.05);
      add(o, ink, 2.0, 2.95);
    }
    // 3 worktree boxes + hatching on the back faces
    {
      const o: number[] = [], h: number[] = [];
      const w = 1.1, hh = 0.85, d = 1.5;
      for (const k of ["B", "C", "D", "E", "F"] as NK[]) {
        const [x, y] = N[k];
        rect(o, x - w, y - hh, x + w, y + hh, 0, 0.04);
        for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) line(o, [x + sx * w, y + sy * hh, 0], [x + sx * w, y + sy * hh, -d], 0.006);
        rect(o, x - w, y - hh, x + w, y + hh, -d, 0.03);
        for (let c = -(w + hh) * 1.0; c < (w + hh); c += 0.3) {
          const lo = Math.max(-w, -hh - c), hi = Math.min(w, hh - c);
          if (hi - lo > 0.12) line(h, [x + lo, y + lo + c, -d], [x + hi, y + hi + c, -d], 0.005);
        }
      }
      add(o, ink, 3.05, 3.75);
      add(h, thin, 3.45, 3.95);
    }
    // 4 gates: tick marks across every hand-off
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
    // 5 verifier: red pen circles node E and flicks out to the margin
    {
      const o: number[] = [], t: number[] = [];
      const pts: V3[] = [];
      const [cx, cy] = N.E;
      const M = 80;
      for (let i = 0; i <= M; i++) {
        const u = i / M;
        const a = -2.3 + u * 6.283 * 1.14;
        const r = 1.62 + 0.2 * u + 0.05 * Math.sin(u * 9) + jit(0.012);
        pts.push([cx + Math.cos(a) * r * 1.08, cy + Math.sin(a) * r * 0.96, 0.1]);
      }
      poly(o, pts);
      const last = pts[pts.length - 1]!;
      path(t, [last, [last[0] - 1.1, last[1] - 0.05, 0.1], [-3.7, last[1] - 0.2, 0.1]], 0.02);
      add(o, red, 5.12, 5.75);
      add(t, red, 5.72, 5.92);
    }
    // 6 merge: heavy retrace into G, drop onto main, red stamp
    {
      const o: number[] = [];
      for (const e of [E.EG!, E.FG!]) poly(o, bez(e.c[0], e.c[1], e.c[2], e.c[3], 22));
      line(o, [0, -2.85, 0], [0, -4.1, 0], 0.01);
      add(o, heavy, 6.05, 6.5);
      const b: number[] = [];
      line(b, [-5, -4.3, 0], [5, -4.3, 0], 0.01);
      for (const x of [-4.2, -2.4, 2.4, 4.2]) ring(b, x, -4.3, 0.13, 0, 14);
      ring(b, 0, -4.3, 0.22, 0, 18);
      add(b, heavy, 6.3, 6.75);
      const s: number[] = [];
      for (const k of [0, 1]) {
        const a = 0.12 + k * 0.03, c = Math.cos(a), si = Math.sin(a), q = 0.98 + k * 0.06;
        const cs: V3[] = ([[-q, -q], [q, -q], [q, q], [-q, q], [-q, -q + 0.1]] as const).map(([x, y]) => [N.G[0] + x * c - y * si, N.G[1] + x * si + y * c, 0.1]);
        poly(s, cs);
      }
      add(s, redHeavy, 6.6, 6.95);
    }
    // 7 lab: shadow route, SQLite, drops, a diff, the feedback loop
    {
      const sh: number[] = [];
      for (const e of [E.CE!, E.EG!]) {
        const pts = bez(e.c[0], e.c[1], e.c[2], e.c[3], 22).map((p): V3 => [p[0] - 0.6, p[1], -0.7]);
        poly(sh, pts);
      }
      add(sh, dash, 7.05, 7.45);
      const cy: number[] = [];
      const cx0 = -3.0, rx = 1.3, ry = 0.3;
      const el = (cyy: number, a0: number, a1: number): void => {
        const pts: V3[] = [];
        for (let i = 0; i <= 28; i++) { const a = a0 + (a1 - a0) * (i / 28); pts.push([cx0 + Math.cos(a) * rx, cyy + Math.sin(a) * ry, 0]); }
        poly(cy, pts);
      };
      el(-5.2, 0, 6.283); el(-6.7, 3.1416, 6.283);
      line(cy, [cx0 - rx, -5.2, 0], [cx0 - rx, -6.7, 0], 0.01); line(cy, [cx0 + rx, -5.2, 0], [cx0 + rx, -6.7, 0], 0.01);
      add(cy, ink, 7.25, 7.6);
      const dr: number[] = [];
      for (const x of [-3.8, -3.0, -2.2]) line(dr, [x, -4.4, 0], [x, -4.95, 0], 0.005);
      add(dr, dash, 7.4, 7.65);
      const di: number[] = [], dred: number[] = [];
      [[-5.1, 3.0, 0], [-5.5, 2.2, 1], [-5.9, 3.1, 0], [-6.3, 2.6, 1], [-6.7, 1.7, 0]].forEach(([y, len, r]) => {
        line(r ? dred : di, [1.5, y!, 0], [1.5 + len!, y!, 0], 0.012);
      });
      line(dred, [0.95, -5.5, 0], [1.2, -5.5, 0], 0.003);
      line(dred, [0.95, -6.3, 0], [1.2, -6.3, 0], 0.003); line(dred, [1.075, -6.175, 0], [1.075, -6.425, 0], 0.003);
      add(di, ink, 7.55, 7.85); add(dred, red, 7.6, 7.9);
      const fb: number[] = [];
      const fp: V3[] = [...bez([-4.3, -5.9, 0], [-5.1, -5.9, 0], [-5.2, -5.2, 0], [-5.2, -4.4, 0], 10), [-5.2, 0, 0], [-5.2, 6.2, 0], ...bez([-5.2, 6.2, 0], [-5.2, 6.2, 0], [-3, 6.2, 0], [-0.95, 6.2, 0], 10)];
      poly(fb, fp);
      seg(fb, [-0.95, 6.2, 0], [-1.3, 6.4, 0]); seg(fb, [-0.95, 6.2, 0], [-1.3, 6.0, 0]);
      add(fb, dash, 7.7, 8.05);
    }
    // 8 machine boundary, providers, no keys
    {
      const f: number[] = [];
      rect(f, -5.8, -7.6, 5.8, 9.7, 0, 0.06);
      add(f, frame, 8.05, 8.5);
      const cm: number[] = [];
      for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) {
        const x = sx * 5.8, y = sy === -1 ? -7.6 : 9.7;
        seg(cm, [x + sx * 0.25, y, 0], [x + sx * 0.8, y, 0]);
        seg(cm, [x, y + sy * 0.25, 0], [x, y + sy * 0.8, 0]);
      }
      add(cm, thin, 8.4, 8.6);
      const p: number[] = [];
      path(p, [[0.74, 6.2, 0], [1.7, 6.2, 0], [1.7, 8.2, 0]], 0.006);
      line(p, [1.7, 6.2, 0], [1.7, 5.2, 0], 0.006);
      for (const y of [8.2, 7.2, 6.2, 5.2]) { line(p, [1.7, y, 0], [2.42, y, 0], 0.006); rect(p, 2.45, y - 0.25, 2.95, y + 0.25, 0, 0.03); }
      add(p, ink, 8.4, 8.85);
      const k: number[] = [], ks: number[] = [];
      ring(k, -4.3, 8.1, 0.3, 0, 18);
      line(k, [-4.0, 8.1, 0], [-2.7, 8.1, 0], 0.005);
      line(k, [-3.1, 8.1, 0], [-3.1, 7.8, 0], 0.003); line(k, [-2.8, 8.1, 0], [-2.8, 7.8, 0], 0.003);
      line(ks, [-4.8, 8.7, 0.1], [-2.5, 7.5, 0.1], 0.01);
      add(k, ink, 8.6, 8.8); add(ks, redHeavy, 8.75, 8.95);
    }
    // 9 the button
    this.fillMat = new MeshBasicMaterial({ color: RED, transparent: true, opacity: 0, depthTest: false, depthWrite: false });
    this.fill = new Mesh(new PlaneGeometry(0.62, 0.62), this.fillMat);
    this.fill.position.set(N.G[0], N.G[1], 0.12);
    this.fill.renderOrder = 99;
    this.fill.visible = false;
    this.world.add(this.fill);

    this.tags = tagEls.map((el) => {
      const [x, y, z] = el.dataset.pos!.split(",").map(Number) as [number, number, number];
      return { el, x, y, z, from: Number(el.dataset.from), to: Number(el.dataset.to), op: -1 };
    });
  }

  resize(w: number, h: number, dpr: number): void {
    this.W = Math.max(1, w); this.H = Math.max(1, h);
    this.renderer.setPixelRatio(dpr);
    this.renderer.setSize(this.W, this.H, false);
    for (const m of this.mats) m.resolution.set(this.W, this.H);
    this.rot = this.W / this.H > 1.15;
    this.world.rotation.z = this.rot ? Math.PI / 2 : 0;
  }

  /** f: draw progress in chapter units; camF: camera position in chapter units. */
  update(f: number, camF: number): void {
    for (const e of this.els) e.s.set((f - e.a) / (e.b - e.a));
    this.scribbleMat.opacity = 1 - smooth((f - 0.95) / 0.4);
    const bt = clamp01((f - 9.0) / 0.3);
    this.fillMat.opacity = bt;
    this.fill.visible = bt > 0;

    const i = Math.min(9, Math.max(0, Math.floor(camF)));
    const k = smooth((camF - i - 0.45) / 0.55);
    const A = KF[i]!, B = KF[Math.min(9, i + 1)]!;
    const g = (n: number): number => A[n]! + (B[n]! - A[n]!) * k;
    const cx = g(0), cy = g(1), hx = g(2) * 1.07, hy = g(3) * 1.07, yaw = g(4), pitch = g(5);
    const asp = this.W / this.H;
    const halfH = this.rot ? Math.max(hx, hy / asp) : Math.max(hy, hx / asp);
    const c = this.cam;
    c.left = -halfH * asp; c.right = halfH * asp; c.top = halfH; c.bottom = -halfH;
    c.updateProjectionMatrix();
    if (this.rot) this.tgt.set(-cy, cx, 0); else this.tgt.set(cx, cy, 0);
    const R = 40, cp = Math.cos(pitch);
    c.position.set(this.tgt.x + Math.sin(yaw) * cp * R, this.tgt.y + Math.sin(pitch) * R, Math.cos(yaw) * cp * R);
    c.lookAt(this.tgt);
    this.world.updateMatrixWorld();
    c.updateMatrixWorld();
    this.layoutTags(f);
  }

  private layoutTags(f: number): void {
    const hw = this.W / 2, hh = this.H / 2;
    for (const t of this.tags) {
      const op = Math.round(clamp01((f - t.from) / 0.14) * clamp01((t.to - f) / 0.14) * 10) / 10;
      if (op !== t.op) { t.op = op; t.el.style.opacity = String(op); }
      if (op === 0) continue;
      this.v.set(t.x, t.y, t.z).applyMatrix4(this.world.matrixWorld).project(this.cam);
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
    this.fill.geometry.dispose();
    this.fillMat.dispose();
    this.renderer.dispose();
  }
}
