import * as THREE from "three";

/**
 * Scroll-driven story scene: one Points cloud (single geometry, single draw call) that morphs
 * between 10 hand-built "formations" (one per chapter) on the GPU, plus a tiny second Points
 * object for the gate pulses. Positions are never rebuilt per frame; only two uniforms change.
 */
export const CHAPTERS = 10;
const N = 1800;
type V3 = [number, number, number];

const col = (h: string): V3 => {
  const n = parseInt(h.slice(1), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
};
const C = {
  violet: col("#a78bfa"), cyan: col("#38bdf8"), green: col("#4ade80"), amber: col("#fbbf24"),
  red: col("#f87171"), orange: col("#fb923c"), pink: col("#f472b6"), gray: col("#64748b"),
};
const dim = (c: V3, k: number): V3 => [c[0] * k, c[1] * k, c[2] * k];

function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

class Form {
  pos = new Float32Array(N * 3);
  col = new Float32Array(N * 3);
  size = new Float32Array(N);
  i = 0;
  noise = 0.05;
  sway = 1;
  r: () => number;
  constructor(seed: number, noise = 0.05, sway = 1) {
    this.r = rng(seed * 7919 + 13);
    this.noise = noise;
    this.sway = sway;
  }
  add(p: V3, c: V3, s: number): void {
    if (this.i >= N) return;
    const k = this.i++;
    this.pos.set(p, k * 3);
    this.col.set(c, k * 3);
    this.size[k] = s;
  }
  sphere(c: V3, rad: number, n: number, color: V3, s: number, shell = true): void {
    for (let k = 0; k < n; k++) {
      const th = this.r() * Math.PI * 2, ph = Math.acos(2 * this.r() - 1);
      const rr = shell ? rad * (0.93 + 0.07 * this.r()) : rad * Math.cbrt(this.r());
      this.add([c[0] + rr * Math.sin(ph) * Math.cos(th), c[1] + rr * Math.cos(ph), c[2] + rr * Math.sin(ph) * Math.sin(th)], color, s);
    }
  }
  line(a: V3, b: V3, n: number, color: V3, s: number, jit = 0.03): void {
    for (let k = 0; k < n; k++) {
      const u = this.r();
      this.add([a[0] + (b[0] - a[0]) * u + (this.r() - 0.5) * jit, a[1] + (b[1] - a[1]) * u + (this.r() - 0.5) * jit, a[2] + (b[2] - a[2]) * u + (this.r() - 0.5) * jit], color, s);
    }
  }
  ring(c: V3, rad: number, n: number, color: V3, s: number, axis: "x" | "y" | "z" = "z"): void {
    for (let k = 0; k < n; k++) {
      const a = (k / n) * Math.PI * 2 + (this.r() - 0.5) * 0.05;
      const u = Math.cos(a) * rad, v = Math.sin(a) * rad;
      this.add(axis === "z" ? [c[0] + u, c[1] + v, c[2]] : axis === "x" ? [c[0], c[1] + u, c[2] + v] : [c[0] + u, c[1], c[2] + v], color, s);
    }
  }
  box(c: V3, d: V3, n: number, color: V3, s: number): void {
    const [hx, hy, hz] = [d[0] / 2, d[1] / 2, d[2] / 2];
    const corner = (i: number): V3 => [c[0] + (i & 1 ? hx : -hx), c[1] + (i & 2 ? hy : -hy), c[2] + (i & 4 ? hz : -hz)];
    const edges: [number, number][] = [];
    for (let i = 0; i < 8; i++) for (const bit of [1, 2, 4]) if (!(i & bit)) edges.push([i, i | bit]);
    const per = Math.ceil(n / edges.length);
    for (const [a, b] of edges) this.line(corner(a), corner(b), per, color, s, 0.015);
  }
  path(fn: (u: number) => V3, n: number, color: V3, s: number): void {
    for (let k = 0; k < n; k++) this.add(fn(this.r()), color, s);
  }
  node(c: V3, color: V3, size: number, halo = 26): void {
    this.add(c, color, size);
    this.sphere(c, 0.4, halo, color, 1.2);
  }
  finish(cloud: V3 = [0.1, 0.14, 0.26], size = 0.75, ext: V3 = [4.8, 3.1, 2.4]): this {
    while (this.i < N) {
      const th = this.r() * Math.PI * 2, ph = Math.acos(2 * this.r() - 1), rr = Math.cbrt(this.r());
      this.add([ext[0] * rr * Math.sin(ph) * Math.cos(th), ext[1] * rr * Math.cos(ph), ext[2] * rr * Math.sin(ph) * Math.sin(th)], cloud, size);
    }
    return this;
  }
}

function buildForms(): Form[] {
  const F: Form[] = [];

  // 0 Hook: tangled scribbles and warm noise
  {
    const f = new Form(0, 0.34, 1.6);
    const cols = [C.red, C.amber, C.red, C.gray, C.orange, C.amber, C.red, C.violet];
    for (let k = 0; k < 8; k++) {
      const a = 2 + (k % 4), b = 3 + ((k * 2) % 5), p = k * 1.7, q = k * 0.9;
      f.path((u) => [Math.sin(a * u * 6.283 + p) * 3.7, Math.cos(b * u * 6.283 + q) * 2.5, Math.sin((a + b) * u * 6.283) * 1.6], 120, dim(cols[k]!, 0.8), 1.15);
    }
    while (f.i < N) {
      const c = [C.red, C.amber, C.gray, dim(C.violet, 0.6)][Math.floor(f.r() * 4)]!;
      f.add([(f.r() - 0.5) * 8.6, (f.r() - 0.5) * 5.6, (f.r() - 0.5) * 4], dim(c, 0.7), 0.7 + f.r());
    }
    F.push(f);
  }
  // 1 One main agent: you -> core
  {
    const f = new Form(1, 0.05, 1);
    f.node([0, 0, 0], C.violet, 9, 50);
    f.sphere([0, 0, 0], 1.35, 520, C.violet, 1.05);
    f.ring([0, 0, 0], 2.3, 150, dim(C.cyan, 0.7), 0.9, "z");
    f.ring([0, 0, 0], 2.0, 120, dim(C.violet, 0.8), 0.8, "x");
    f.node([-3.4, 0, 0], C.cyan, 5, 24);
    f.line([-3.4, 0, 0], [-1.45, 0, 0], 70, dim(C.cyan, 0.8), 0.9);
    F.push(f.finish());
  }
  // 2 Split: DAG
  {
    const f = new Form(2, 0.05, 1);
    const you: V3 = [-3.7, 0, 0], core: V3 = [-2.1, 0, 0];
    const A: V3 = [-0.1, 1.9, 0], B: V3 = [-0.1, -1.9, 0], Cn: V3 = [0.9, 0, 0.4], D: V3 = [3.1, 0.1, 0];
    f.node(you, C.cyan, 4, 18);
    f.node(core, C.violet, 8, 40);
    f.sphere(core, 0.75, 140, C.violet, 1.0);
    for (const s of [A, B, Cn]) { f.node(s, C.cyan, 5, 24); f.sphere(s, 0.5, 60, C.cyan, 0.95); }
    f.node(D, dim(C.violet, 0.9), 5, 22);
    f.line(you, core, 40, dim(C.cyan, 0.8), 0.9);
    for (const s of [A, B, Cn]) f.line(core, s, 80, dim(C.violet, 0.85), 0.95);
    for (const s of [A, B, Cn]) f.line(s, D, 80, dim(C.cyan, 0.75), 0.9);
    F.push(f.finish());
  }
  // 3 Isolation: lanes (worktrees) + your repo box outside
  {
    const f = new Form(3, 0.035, 0.8);
    const core: V3 = [-3.7, 0, 0];
    f.node(core, C.violet, 7, 34);
    for (const y of [1.9, 0, -1.9]) {
      f.box([0.5, y, 0], [5.0, 1.3, 1.3], 300, dim(C.green, 0.9), 1.0);
      f.node([-1.2, y, 0], C.cyan, 4.5, 20);
      f.line([-1.2, y, 0], [2.4, y, 0], 40, dim(C.cyan, 0.5), 0.8);
      f.sphere([1.3, y, 0], 0.35, 30, C.gray, 0.8, false);
      f.line(core, [-2.0, y, 0], 40, dim(C.violet, 0.7), 0.9);
    }
    f.box([3.9, 0, 0], [0.8, 5.8, 1.4], 260, dim(C.amber, 0.85), 1.0);
    F.push(f.finish());
  }
  // 4 Gates
  {
    const f = new Form(4, 0.03, 0.6);
    const gx = [-2.4, -1.1, 0.2, 1.5];
    const gc = [C.cyan, C.green, C.amber, C.violet];
    f.node([-3.7, 0, 0], C.cyan, 4.5, 20);
    f.line([-3.7, 0, 0], [3.5, 0, 0], 150, dim(C.cyan, 0.55), 0.85, 0.02);
    gx.forEach((x, i) => f.ring([x, 0, 0], 1.25, 100, gc[i]!, 1.1, "x"));
    f.node([3.5, 0, 0], C.violet, 9, 50);
    f.sphere([3.5, 0, 0], 0.95, 130, dim(C.violet, 0.9), 1.0);
    F.push(f.finish());
  }
  // 5 Fresh verifier from another family
  {
    const f = new Form(5, 0.04, 0.9);
    f.node([-3.7, 0, 0], C.violet, 4.5, 20);
    f.line([-3.7, 0, 0], [-2.3, 0, 0], 40, dim(C.violet, 0.8), 0.9);
    f.box([-1.5, 0, 0], [1.6, 1.6, 1.6], 170, C.violet, 1.0);
    f.sphere([-1.5, 0, 0], 0.55, 60, dim(C.violet, 0.8), 0.9, false);
    const V: V3 = [2.5, 0, 0];
    f.node(V, C.orange, 9, 50);
    f.sphere(V, 0.95, 130, C.orange, 1.05);
    f.ring(V, 1.6, 120, dim(C.orange, 0.8), 0.9, "z");
    f.ring(V, 2.0, 100, dim(C.orange, 0.6), 0.8, "x");
    for (const [y, z] of [[0.8, 0.8], [-0.8, 0.8], [0.8, -0.8], [-0.8, -0.8]] as [number, number][]) f.line(V, [-0.7, y, z], 45, dim(C.orange, 0.55), 0.8);
    F.push(f.finish());
  }
  // 6 Merge
  {
    const f = new Form(6, 0.035, 0.8);
    const M: V3 = [2.8, 0, 0];
    for (const y of [1.9, 0, -1.9]) {
      f.node([-3.6, y, 0], C.cyan, 4.5, 20);
      f.line([-3.6, y, 0], M, 130, dim(C.cyan, 0.7), 0.95, 0.04);
    }
    f.node(M, C.green, 9, 50);
    f.sphere(M, 1.0, 150, C.green, 1.05);
    f.ring(M, 1.7, 130, dim(C.green, 0.8), 0.9, "z");
    f.ring(M, 2.1, 100, dim(C.green, 0.5), 0.8, "z");
    F.push(f.finish());
  }
  // 7 Learns: shadow A/B chart + advisor
  {
    const f = new Form(7, 0.035, 0.7);
    f.line([-3.4, -2.2, 0], [-3.4, 2.2, 0], 70, dim(C.gray, 1), 0.85);
    f.line([-3.4, -2.2, 0], [3.4, -2.2, 0], 90, dim(C.gray, 1), 0.85);
    const w = (u: number) => Math.sin(u * 19) * 0.08;
    f.path((u) => [-3.4 + u * 6.8, -1.5 + 0.9 * u + w(u), 0], 200, dim(C.cyan, 0.8), 1.0);
    f.path((u) => [-3.4 + u * 6.8, -1.5 + 0.9 * u + 1.7 * Math.pow(u, 1.4) + w(u * 1.3), 0.1], 200, C.green, 1.1);
    f.path((u) => [-3.4 + u * 6.8, -1.5 + 0.9 * u + 1.7 * Math.pow(u, 1.4) + (f.r() - 0.5) * 0.9 * u, (f.r() - 0.5) * 0.3], 180, dim(C.green, 0.45), 0.8);
    f.path((u) => [-3.4 + u * 6.8, -1.5 + 0.9 * u + (f.r() - 0.5) * 0.6 * u, (f.r() - 0.5) * 0.3], 120, dim(C.cyan, 0.4), 0.8);
    f.node([3.1, 2.0, 0], C.amber, 7, 34);
    f.line([3.1, 2.0, 0], [3.4, 0.6, 0], 40, dim(C.amber, 0.6), 0.85);
    F.push(f.finish());
  }
  // 8 Machine: hub + providers + loopback ring
  {
    const f = new Form(8, 0.045, 1);
    f.node([0, 0, 0], C.violet, 9, 44);
    f.sphere([0, 0, 0], 0.9, 140, C.violet, 1.0);
    const pc = [C.amber, C.green, C.cyan, C.pink];
    for (let k = 0; k < 4; k++) {
      const a = Math.PI / 4 + (k * Math.PI) / 2;
      const p: V3 = [Math.cos(a) * 2.6, Math.sin(a) * 2.0, 0];
      f.node(p, pc[k]!, 6.5, 28);
      f.sphere(p, 0.5, 60, pc[k]!, 0.95);
      f.line([0, 0, 0], p, 80, dim(pc[k]!, 0.7), 0.9);
    }
    f.ring([0, 0, 0], 3.55, 260, dim(C.cyan, 0.45), 0.9, "z");
    f.ring([0, 0, 0], 3.55, 120, dim(C.violet, 0.35), 0.8, "y");
    F.push(f.finish());
  }
  // 9 Finale: the logo
  {
    const f = new Form(9, 0.06, 1.2);
    const P: V3 = [-1.4, 0, 0], Cy: V3 = [1.4, 1.6, 0], G: V3 = [1.4, -1.6, 0];
    f.node(P, C.violet, 13, 70); f.sphere(P, 0.85, 220, C.violet, 1.1);
    f.node(Cy, C.cyan, 9, 50); f.sphere(Cy, 0.55, 110, C.cyan, 1.0);
    f.node(G, C.green, 9, 50); f.sphere(G, 0.55, 110, C.green, 1.0);
    f.line([-0.7, 0.3, 0], [0.85, 1.35, 0], 90, dim(C.gray, 1.4), 0.95);
    f.line([-0.7, -0.3, 0], [0.85, -1.35, 0], 90, dim(C.gray, 1.4), 0.95);
    f.ring([0, 0, 0], 3.3, 200, dim(C.violet, 0.5), 0.9, "z");
    F.push(f.finish(dim(C.cyan, 0.32), 0.9, [4.8, 3.1, 2.6]));
  }
  return F;
}

const VERT = /* glsl */ `
attribute vec3 aPosB; attribute vec3 aColA; attribute vec3 aColB;
attribute float aSizeA; attribute float aSizeB; attribute float aPhase;
uniform float uMix, uTime, uNoise, uPR, uScale;
varying vec3 vCol;
void main(){
  vec3 p = mix(position, aPosB, uMix);
  float burst = sin(3.14159 * uMix) * 0.7;
  p += burst * vec3(cos(aPhase*40.0), sin(aPhase*57.0), cos(aPhase*23.0));
  p += uNoise * vec3(sin(uTime*0.9 + aPhase*6.283), cos(uTime*0.7 + aPhase*12.566), sin(uTime*1.1 + aPhase*18.85));
  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  gl_PointSize = mix(aSizeA, aSizeB, uMix) * uPR * uScale / -mv.z;
  vCol = mix(aColA, aColB, uMix);
  gl_Position = projectionMatrix * mv;
}`;
const FRAG = /* glsl */ `
precision mediump float;
varying vec3 vCol; uniform float uAlpha;
void main(){
  vec2 d = gl_PointCoord - 0.5; float r = dot(d,d);
  if (r > 0.25) discard;
  float a = smoothstep(0.25, 0.0, r);
  gl_FragColor = vec4(vCol * (0.55 + 0.9*a), a * uAlpha);
}`;
const PVERT = /* glsl */ `
attribute vec3 aCol; attribute float aSize; uniform float uPR, uScale; varying vec3 vCol;
void main(){ vec4 mv = modelViewMatrix * vec4(position,1.0); gl_PointSize = aSize * uPR * uScale / -mv.z; vCol = aCol; gl_Position = projectionMatrix * mv; }`;

export interface StoryScene {
  /** Continuous chapter position 0..CHAPTERS-1. */
  setProgress(t: number): void;
  setPointer(x: number, y: number): void;
  resize(w: number, h: number): void;
  /** Draw one frame at `time` seconds. */
  render(time: number): void;
  destroy(): void;
}

const smooth = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

export function createStoryScene(canvas: HTMLCanvasElement): StoryScene {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: true, powerPreference: "high-performance" });
  const pr = Math.min(window.devicePixelRatio || 1, 2);
  renderer.setPixelRatio(pr);
  renderer.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 60);
  camera.position.set(0, 0, 11);
  const group = new THREE.Group();
  scene.add(group);

  const forms = buildForms();
  const mk = (f: Form) => ({
    pos: new THREE.BufferAttribute(f.pos, 3),
    col: new THREE.BufferAttribute(f.col, 3),
    size: new THREE.BufferAttribute(f.size, 1),
  });
  const attrs = forms.map(mk);
  const phase = new Float32Array(N);
  const pr0 = rng(99);
  for (let i = 0; i < N; i++) phase[i] = pr0();

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", attrs[0]!.pos);
  geo.setAttribute("aColA", attrs[0]!.col);
  geo.setAttribute("aSizeA", attrs[0]!.size);
  geo.setAttribute("aPosB", attrs[0]!.pos);
  geo.setAttribute("aColB", attrs[0]!.col);
  geo.setAttribute("aSizeB", attrs[0]!.size);
  geo.setAttribute("aPhase", new THREE.BufferAttribute(phase, 1));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 20);
  const uni = {
    uMix: { value: 0 }, uTime: { value: 0 }, uNoise: { value: 0.3 }, uPR: { value: pr }, uScale: { value: 60 }, uAlpha: { value: 0.9 },
  };
  const mat = new THREE.ShaderMaterial({
    vertexShader: VERT, fragmentShader: FRAG, uniforms: uni, transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, mat);
  points.frustumCulled = false;
  group.add(points);

  // gate pulses
  const M = 16;
  const pgeo = new THREE.BufferGeometry();
  const ppos = new Float32Array(M * 3), pcol = new Float32Array(M * 3), psize = new Float32Array(M);
  pgeo.setAttribute("position", new THREE.BufferAttribute(ppos, 3));
  pgeo.setAttribute("aCol", new THREE.BufferAttribute(pcol, 3));
  pgeo.setAttribute("aSize", new THREE.BufferAttribute(psize, 1));
  pgeo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 20);
  const puni = { uPR: { value: pr }, uScale: { value: 60 } };
  const pmat = new THREE.ShaderMaterial({
    vertexShader: PVERT, fragmentShader: FRAG.replace("uniform float uAlpha;", "const float uAlpha = 1.0;"), uniforms: puni,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const pulses = new THREE.Points(pgeo, pmat);
  pulses.frustumCulled = false;
  pulses.visible = false;
  group.add(pulses);

  let seg = -1, mixE = 0, noise = 0.3, sway = 1, w4 = 0;
  let px = 0, py = 0, cx = 0, cy = 0, W = 1, H = 1;
  let last = 0, sized = false;

  function setSeg(s: number): void {
    seg = s;
    const a = attrs[s]!, b = attrs[Math.min(s + 1, CHAPTERS - 1)]!;
    geo.setAttribute("position", a.pos); geo.setAttribute("aColA", a.col); geo.setAttribute("aSizeA", a.size);
    geo.setAttribute("aPosB", b.pos); geo.setAttribute("aColB", b.col); geo.setAttribute("aSizeB", b.size);
  }

  function layout(): void {
    const aspect = W / H;
    const visH = 2 * 11 * Math.tan((45 * Math.PI) / 360);
    const visW = visH * aspect;
    camera.aspect = aspect;
    camera.updateProjectionMatrix();
    if (W >= 760 && aspect > 1.15) {
      group.position.x = visW * 0.19;
      group.scale.setScalar(Math.min(1.25, (visW * 0.56) / 9.2, (visH * 0.82) / 6.2));
    } else {
      group.position.x = 0;
      group.scale.setScalar(Math.min(1.3, (visW * 0.96) / 9.4, (visH * 0.92) / 6.4));
    }
    uni.uScale.value = puni.uScale.value = (H * pr) / 14;
  }

  function updatePulses(time: number): void {
    const gx = [-2.4, -1.1, 0.2, 1.5], x0 = -3.7, x1 = 3.5, failX = gx[2]!;
    for (let i = 0; i < M; i++) {
      const u = (time * 0.1 + i / M) % 1;
      const fails = i % 3 === 1;
      let x: number, c: V3 = C.cyan, s = 2.6;
      if (!fails) {
        x = x0 + u * (x1 - x0);
        if (x > 1.6) c = C.violet;
      } else if (u < 0.55) {
        x = x0 + (u / 0.55) * (failX - 0.15 - x0);
        c = u > 0.45 ? C.amber : C.cyan;
      } else {
        const k = (u - 0.55) / 0.45;
        x = failX - 0.15 - k * 1.9;
        c = C.red;
        s = 2.6 * (1 - k * 0.8);
      }
      ppos[i * 3] = x; ppos[i * 3 + 1] = Math.sin(i * 3.1) * 0.14; ppos[i * 3 + 2] = Math.cos(i * 2.3) * 0.14;
      pcol.set(c, i * 3);
      psize[i] = s * Math.min(1, w4 * 1.4);
    }
    (pgeo.getAttribute("position") as THREE.BufferAttribute).needsUpdate = true;
    (pgeo.getAttribute("aCol") as THREE.BufferAttribute).needsUpdate = true;
    (pgeo.getAttribute("aSize") as THREE.BufferAttribute).needsUpdate = true;
  }

  return {
    setProgress(t) {
      const tc = Math.min(CHAPTERS - 1, Math.max(0, t));
      const s = Math.min(CHAPTERS - 2, Math.floor(tc));
      if (s !== seg) setSeg(s);
      const m = smooth(0.18, 0.82, tc - s);
      mixE = m;
      uni.uMix.value = m;
      const fa = forms[s]!, fb = forms[s + 1]!;
      noise = fa.noise + (fb.noise - fa.noise) * m;
      sway = fa.sway + (fb.sway - fa.sway) * m;
      uni.uNoise.value = noise;
      w4 = s === 3 ? m : s === 4 ? 1 - m : 0;
      pulses.visible = w4 > 0.01;
    },
    setPointer(x, y) { px = x; py = y; },
    resize(w, h) {
      const nw = Math.max(1, w), nh = Math.max(1, h);
      if (nw === W && nh === H && sized) return; // mobile URL-bar resizes: avoid clearing the canvas
      sized = true;
      W = nw; H = nh;
      renderer.setSize(W, H, false);
      layout();
    },
    render(time) {
      const dt = Math.min(0.1, Math.max(0, time - last));
      last = time;
      cx += (px - cx) * Math.min(1, dt * 4);
      cy += (py - cy) * Math.min(1, dt * 4);
      uni.uTime.value = time;
      group.rotation.y = Math.sin(time * 0.22) * 0.28 * sway + cx * 0.22;
      group.rotation.x = Math.sin(time * 0.17) * 0.06 * sway - cy * 0.12;
      if (pulses.visible) updatePulses(time);
      void mixE;
      renderer.render(scene, camera);
    },
    destroy() {
      geo.dispose(); pgeo.dispose(); mat.dispose(); pmat.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
    },
  };
}
