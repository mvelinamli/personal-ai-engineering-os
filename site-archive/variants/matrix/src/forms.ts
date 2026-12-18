// Target point sets for every form. Deterministic (no Math.random), built once
// into a float texture: per form, ROWS rows of position+red and ROWS rows of
// normal. The vertex shader interpolates between two forms.
export const N = 16384;
export const TEX_W = 1024;
export const ROWS = N / TEX_W; // 16
export const FORMS = 9;
export const TEX_H = FORMS * ROWS * 2;

type V3 = [number, number, number];

class Form {
  p: number[] = [];
  n: number[] = [];
  add(x: number, y: number, z: number, nx: number, ny: number, nz: number, red: number, edge = 0): void {
    const l = Math.hypot(nx, ny, nz) || 1;
    this.p.push(x, y, z, red);
    this.n.push(nx / l, ny / l, nz / l, edge);
  }
  get count(): number { return this.p.length / 4; }
}

const PHI = 0.7548776662466927;
const PSI = 0.5698402909980532;

function alloc(weights: number[], total: number): number[] {
  const s = weights.reduce((a, b) => a + b, 0);
  const out = weights.map((w) => Math.floor((w / s) * total));
  let rest = total - out.reduce((a, b) => a + b, 0);
  for (let i = 0; rest > 0; i = (i + 1) % out.length, rest--) out[i]!++;
  return out;
}

function sphere(f: Form, c: V3, r: number, count: number, red = 0): void {
  for (let i = 0; i < count; i++) {
    const y = 1 - (2 * (i + 0.5)) / count;
    const rad = Math.sqrt(1 - y * y);
    const th = i * 2.399963229728653;
    const nx = Math.cos(th) * rad, nz = Math.sin(th) * rad;
    f.add(c[0] + r * nx, c[1] + r * y, c[2] + r * nz, nx, y, nz, red);
  }
}

function box(f: Form, c: V3, s: V3, count: number, red = 0): void {
  const [sx, sy, sz] = s;
  const faces = [
    { a: sy * sz, n: [1, 0, 0] }, { a: sy * sz, n: [-1, 0, 0] },
    { a: sx * sz, n: [0, 1, 0] }, { a: sx * sz, n: [0, -1, 0] },
    { a: sx * sy, n: [0, 0, 1] }, { a: sx * sy, n: [0, 0, -1] },
  ];
  const cnt = alloc(faces.map((q) => q.a), count);
  faces.forEach((q, fi) => {
    for (let k = 0; k < cnt[fi]!; k++) {
      const u = ((k * PHI + 0.37) % 1) - 0.5, v = ((k * PSI + 0.61) % 1) - 0.5;
      const [nx, ny, nz] = q.n as V3;
      let x = 0, y = 0, z = 0;
      if (nx) { x = nx * sx / 2; y = u * sy; z = v * sz; }
      else if (ny) { y = ny * sy / 2; x = u * sx; z = v * sz; }
      else { z = nz * sz / 2; x = u * sx; y = v * sy; }
      f.add(c[0] + x, c[1] + y, c[2] + z, nx, ny, nz, red);
    }
  });
}

function line(f: Form, a: V3, b: V3, count: number, red = 0): void {
  for (let i = 0; i < count; i++) {
    const t = count === 1 ? 0.5 : i / (count - 1);
    f.add(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, 0, 0.2, 1, red, 1);
  }
}

function edges(f: Form, c: V3, s: V3, count: number, red = 0): void {
  const h = [s[0] / 2, s[1] / 2, s[2] / 2];
  const cs: V3[] = [];
  for (const x of [-1, 1]) for (const y of [-1, 1]) for (const z of [-1, 1]) cs.push([c[0] + x * h[0]!, c[1] + y * h[1]!, c[2] + z * h[2]!]);
  const pairs: [number, number][] = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
  const cnt = alloc(pairs.map(() => 1), count);
  pairs.forEach(([a, b], i) => line(f, cs[a]!, cs[b]!, cnt[i]!, red));
}

function torus(f: Form, c: V3, R: number, r: number, count: number, tilt = 0, red = 0): void {
  const ct = Math.cos(tilt), st = Math.sin(tilt);
  for (let i = 0; i < count; i++) {
    const u = (i / count) * Math.PI * 2;
    const v = i * 2.399963229728653;
    const cu = Math.cos(u), su = Math.sin(u), cv = Math.cos(v), sv = Math.sin(v);
    let x = (R + r * cv) * cu, y = r * sv, z = (R + r * cv) * su;
    let nx = cv * cu, ny = sv, nz = cv * su;
    // tilt about z
    [x, y] = [x * ct - y * st, x * st + y * ct];
    [nx, ny] = [nx * ct - ny * st, nx * st + ny * ct];
    f.add(c[0] + x, c[1] + y, c[2] + z, nx, ny, nz, red);
  }
}

function octa(f: Form, r: number, count: number, red = 0): void {
  const tone = 2;
  const ry = 0.3, rx = 0.32;
  const rot = (v: V3): V3 => {
    const x1 = v[0] * Math.cos(ry) + v[2] * Math.sin(ry), z1 = -v[0] * Math.sin(ry) + v[2] * Math.cos(ry);
    return [x1, v[1] * Math.cos(rx) - z1 * Math.sin(rx), v[1] * Math.sin(rx) + z1 * Math.cos(rx)];
  };
  const sg = [1, -1];
  const tris: [V3, V3, V3][] = [];
  for (const sx of sg) for (const sy of sg) for (const sz of sg) tris.push([[sx * r, 0, 0], [0, sy * r, 0], [0, 0, sz * r]]);
  const cnt = alloc(tris.map(() => 1), count);
  tris.forEach(([a, b, c], ti) => {
    const n: V3 = [a[0] + b[0] + c[0], a[1] + b[1] + c[1], a[2] + b[2] + c[2]];
    for (let k = 0; k < cnt[ti]!; k++) {
      let u = (k * PHI + 0.21) % 1, v = (k * PSI + 0.43) % 1;
      if (u + v > 1) { u = 1 - u; v = 1 - v; }
      const w = 1 - u - v;
      const q = rot([a[0] * u + b[0] * v + c[0] * w, a[1] * u + b[1] * v + c[1] * w, a[2] * u + b[2] * v + c[2] * w]);
      const nn = rot(n);
      f.add(q[0], q[1], q[2], nn[0], nn[1], nn[2], red, tone);
    }
  });
}

function octaEdges(f: Form, r: number, count: number, red = 0): void {
  const ry = 0.3, rx = 0.32;
  const rot = (v: V3): V3 => {
    const x1 = v[0] * Math.cos(ry) + v[2] * Math.sin(ry), z1 = -v[0] * Math.sin(ry) + v[2] * Math.cos(ry);
    return [x1, v[1] * Math.cos(rx) - z1 * Math.sin(rx), v[1] * Math.sin(rx) + z1 * Math.cos(rx)];
  };
  const vs: V3[] = [[r, 0, 0], [-r, 0, 0], [0, r, 0], [0, -r, 0], [0, 0, r], [0, 0, -r]];
  const pairs: [number, number][] = [];
  for (let i = 0; i < 6; i++) for (let j = i + 1; j < 6; j++) if (Math.abs(i - j) !== 1 || i % 2 === 1) pairs.push([i, j]);
  const ps = pairs.filter(([i, j]) => !(i % 2 === 0 && j === i + 1));
  const cnt = alloc(ps.map(() => 1), count);
  ps.forEach(([i, j], k) => line(f, rot(vs[i]!), rot(vs[j]!), cnt[k]!, red));
}

function rect(f: Form, x0: number, y0: number, x1: number, y1: number, s: number): void {
  for (let x = x0 + s / 2; x < x1; x += s) for (let y = y0 + s / 2; y < y1; y += s) f.add(x, y, 0, 0, 0.1, 1, 0);
}

function finish(f: Form, pos: Float32Array<ArrayBuffer>, form: number): void {
  const len = f.count;
  for (let i = 0; i < N; i++) {
    const j = len >= N ? Math.floor((i * len) / N) : i % len;
    const x = i % TEX_W, y = Math.floor(i / TEX_W);
    const o1 = ((form * ROWS * 2 + y) * TEX_W + x) * 4;
    const o2 = ((form * ROWS * 2 + ROWS + y) * TEX_W + x) * 4;
    for (let k = 0; k < 4; k++) { pos[o1 + k] = f.p[j * 4 + k]!; pos[o2 + k] = f.n[j * 4 + k]!; }
  }
}

export function buildForms(): Float32Array<ArrayBuffer> {
  const data = new Float32Array(new ArrayBuffer(TEX_W * TEX_H * 16));
  const forms: Form[] = [];
  const mk = (fn: (f: Form) => void): void => { const f = new Form(); fn(f); forms.push(f); };

  // 0  hero: the main agent, a sphere
  mk((f) => sphere(f, [0, 0, 0], 0.85, N));

  // 1  providers: four socket housings (wire box) with two pins, one bus
  mk((f) => {
    const xs = [-0.96, -0.32, 0.32, 0.96];
    const w = [...xs.map(() => 1.3), ...xs.map(() => 0.8), ...xs.map(() => 0.8), ...xs.map(() => 0.5), 1.6];
    const c = alloc(w, N);
    let k = 0;
    xs.forEach((x) => edges(f, [x, 0.12, 0], [0.4, 0.4, 0.2], c[k++]!));
    xs.forEach((x) => box(f, [x - 0.07, 0.12, 0.02], [0.05, 0.16, 0.28], c[k++]!));
    xs.forEach((x) => box(f, [x + 0.07, 0.12, 0.02], [0.05, 0.16, 0.28], c[k++]!));
    xs.forEach((x) => line(f, [x, -0.13, 0], [x, -0.52, 0], c[k++]!));
    line(f, [-1.1, -0.52, 0], [1.1, -0.52, 0], c[k++]!);
  });

  // 2  main agent plus its context slice
  mk((f) => {
    const c = alloc([5, 2.6], N);
    sphere(f, [0, 0, 0], 0.62, c[0]!);
    torus(f, [0, 0, 0], 1.0, 0.035, c[1]!, 0.38);
  });

  // 3  planner DAG
  mk((f) => {
    const nodes: V3[] = [[-1.0, 0, 0], [-0.35, 0.55, 0.15], [-0.35, 0, -0.1], [-0.35, -0.55, 0.1], [0.3, 0.3, 0.1], [0.3, -0.3, -0.1], [0.95, 0, 0]];
    const es: [number, number][] = [[0, 1], [0, 2], [0, 3], [1, 4], [2, 4], [2, 5], [3, 5], [4, 6], [5, 6]];
    const c = alloc([...nodes.map(() => 1.2), ...es.map(() => 0.8)], N);
    nodes.forEach((p, i) => sphere(f, p, 0.15, c[i]!));
    es.forEach(([a, b], i) => line(f, nodes[a]!, nodes[b]!, c[nodes.length + i]!));
  });

  // 4  workers: solid cube inside a transparent worktree frame
  mk((f) => {
    const xs = [-0.86, 0, 0.86];
    const ys = [0.14, -0.14, 0.14];
    const c = alloc([...xs.map(() => 2.4), ...xs.map(() => 2.2)], N);
    xs.forEach((x, i) => box(f, [x, ys[i]!, 0], [0.28, 0.28, 0.28], c[i]!));
    xs.forEach((x, i) => edges(f, [x, ys[i]!, 0], [0.64, 0.64, 0.64], c[3 + i]!));
  });

  // 5  gates: four stacked rings, the diff passing through
  mk((f) => {
    const ys = [-0.78, -0.26, 0.26, 0.78];
    const c = alloc([...ys.map(() => 2.4), 0.9, 1.1], N);
    ys.forEach((y, i) => torus(f, [0, y, 0], 0.66, 0.07, c[i]!));
    box(f, [0, 0, 0], [0.2, 0.2, 0.2], c[4]!);
    line(f, [0, -1.0, 0], [0, 1.0, 0], c[5]!);
  });

  // 6  verifier: octahedron, red because it flags something
  mk((f) => {
    const c = alloc([5, 1.2], N);
    octa(f, 0.98, c[0]!, 1);
    octaEdges(f, 0.98, c[1]!, 1);
  });

  // 7  merge: one bar (main) and the red approval cell at its end
  mk((f) => {
    const c = alloc([7, 1.4], N);
    box(f, [-0.17, 0, 0], [1.56, 0.3, 0.3], c[0]!);
    box(f, [0.81, 0, 0], [0.28, 0.3, 0.3], c[1]!, 1);
  });

  // 16  lab: dot bar chart (illustrative heights)
  mk((f) => {
    const hs = [0.5, 0.85, 0.65, 1.15, 0.95, 1.45, 1.25];
    const bw = 0.19, gap = 0.1;
    const total = hs.length * bw + (hs.length - 1) * gap;
    const area = hs.reduce((a, h) => a + h * bw, 0) + 2.1 * 0.04;
    const s = Math.sqrt(area / (N * 0.9));
    const x0 = -total / 2, base = -0.72;
    hs.forEach((h, i) => rect(f, x0 + i * (bw + gap), base, x0 + i * (bw + gap) + bw, base + h, s));
    rect(f, -1.05, base - 0.07, 1.05, base - 0.03, s);
  });

  forms.forEach((f, i) => finish(f, data, i));
  return data;
}
