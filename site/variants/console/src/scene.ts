// The run as a graph. Loaded lazily (this module is the only importer of three).
// Flat colours, crisp edges, one directional light. No allocation inside the frame loop.
import {
  AmbientLight, BoxGeometry, BufferAttribute, BufferGeometry, Color, CylinderGeometry,
  DirectionalLight, EdgesGeometry, Group, LineBasicMaterial, LineSegments, Mesh,
  MeshBasicMaterial, MeshLambertMaterial, OctahedronGeometry, PerspectiveCamera, Scene,
  TorusGeometry, Vector3, WebGLRenderer,
} from "three";

export interface GraphScene {
  set(step: number, shown: number, p: number): void;
  resize(): void;
  setActive(v: boolean): void;
  dispose(): void;
}

// node indices: 0 planner, 1..4 tasks t1..t4, 5 verifier, 6 main
const POS: ReadonlyArray<readonly [number, number]> = [
  [-5.4, 0], [-2.8, -0.8], [-0.2, -2.4], [-0.2, 0.8], [-2.8, 2.4], [2.6, 0], [5.2, 0],
];
const NAMES = ["main agent", "t1", "t2", "t3", "t4", "reviewer", "main"];
const SUB = ["", "limiter", "route", "tests", "docs", "other family", ""];
const EDGES: ReadonlyArray<readonly [number, number]> = [
  [0, 1], [0, 4], [1, 2], [1, 3], [2, 5], [3, 5], [4, 5], [5, 6],
];
const NN = POS.length;
const PX = new Float32Array(NN);
const PZ = new Float32Array(NN);
let flip = false;
const NE = EDGES.length;
const Y = 0.42;

// state: 0 pending, 1 running or awaiting you, 2 passed, 3 failed (the app's own signal colours)
const FILL = [0x2d2d33, 0xf5a524, 0x34c27a, 0xef4444].map((c) => new Color(c));
const LINE = [0x7b7b86, 0xffd37f, 0x8bf0b9, 0xff9a9a].map((c) => new Color(c));
const RING = [0x4a4a53, 0xf5a524, 0x34c27a, 0xef4444].map((c) => new Color(c));

export function createScene(canvas: HTMLCanvasElement, labelsHost: HTMLElement, box: HTMLElement, reduce: boolean): GraphScene | null {
  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
  } catch {
    return null;
  }
  renderer.setClearColor(0x000000, 0);
  const scene = new Scene();
  const camera = new PerspectiveCamera(30, 1, 0.1, 100);
  scene.add(new AmbientLight(0xffffff, 1.55));
  const sun = new DirectionalLight(0xffffff, 1.35);
  sun.position.set(-3, 8, 5);
  scene.add(sun);

  const geoms: BufferGeometry[] = [];
  const mats: Array<{ dispose(): void }> = [];
  const keep = <T extends BufferGeometry>(g: T): T => { geoms.push(g); return g; };

  // ---- nodes ----
  const shapes: BufferGeometry[] = [
    keep(new CylinderGeometry(0.55, 0.55, 0.5, 6)),
    keep(new BoxGeometry(0.8, 0.8, 0.8)), keep(new BoxGeometry(0.8, 0.8, 0.8)),
    keep(new BoxGeometry(0.8, 0.8, 0.8)), keep(new BoxGeometry(0.8, 0.8, 0.8)),
    keep(new OctahedronGeometry(0.62)),
    keep(new BoxGeometry(1.5, 0.55, 1.3)),
  ];
  const nodes: Group[] = [];
  const fill: Color[] = [];
  const edgeCol: Color[] = [];
  const nodeMat: MeshLambertMaterial[] = [];
  const nodeLine: LineBasicMaterial[] = [];
  const appear = new Float32Array(NN);
  const tShow = new Float32Array(NN);
  const tState = new Uint8Array(NN);
  for (let i = 0; i < NN; i++) {
    const g = new Group();
    const m = new MeshLambertMaterial({ color: FILL[0]! });
    const ed = keep(new EdgesGeometry(shapes[i]!, 20));
    const lm = new LineBasicMaterial({ color: LINE[0]! });
    mats.push(m, lm);
    g.add(new Mesh(shapes[i]!, m), new LineSegments(ed, lm));
    g.scale.setScalar(0.001);
    g.visible = false;
    scene.add(g);
    nodes.push(g);
    nodeMat.push(m);
    nodeLine.push(lm);
    fill.push(new Color(FILL[0]!));
    edgeCol.push(new Color(LINE[0]!));
  }

  // ---- worktree tiles (tasks 1..4) and gate rings ----
  const tile = keep(new BoxGeometry(2.3, 0.05, 1.45));
  const tileEdge = keep(new EdgesGeometry(tile));
  const tileMat = new MeshBasicMaterial({ color: 0x1d1d22 });
  const tileLine = new LineBasicMaterial({ color: 0x3b3b44 });
  const ringGeo = keep(new TorusGeometry(0.78, 0.024, 6, 72));
  mats.push(tileMat, tileLine);
  const tiles: Group[] = [];
  const rings: Mesh[] = [];
  const ringMat: MeshBasicMaterial[] = [];
  const ringCur: Color[] = [];
  const laneA = new Float32Array(4);
  const ringA = new Float32Array(4);
  const tLane = new Uint8Array(4);
  const tRing = new Int8Array(4); // -1 hidden, else RING index
  for (let i = 0; i < 4; i++) {
    const g = new Group();
    g.add(new Mesh(tile, tileMat), new LineSegments(tileEdge, tileLine));
        g.scale.set(0.001, 1, 1);
    g.visible = false;
    scene.add(g);
    tiles.push(g);
    const rm = new MeshBasicMaterial({ color: RING[0]! });
    mats.push(rm);
    const r = new Mesh(ringGeo, rm);
    r.rotation.x = Math.PI / 2;
        r.scale.setScalar(0.001);
    r.visible = false;
    scene.add(r);
    rings.push(r);
    ringMat.push(rm);
    ringCur.push(new Color(RING[0]!));
  }

  // ---- dependency edges: one LineSegments, endpoints grow ----
  const ePos = new Float32Array(NE * 6);
  const eCol = new Float32Array(NE * 6);
  const eProg = new Float32Array(NE);
  const eLit = new Float32Array(NE);
  const tEdge = new Uint8Array(NE);
  const eGeo = new BufferGeometry();
  geoms.push(eGeo);
  const eAttrP = new BufferAttribute(ePos, 3);
  const eAttrC = new BufferAttribute(eCol, 3);
  eGeo.setAttribute("position", eAttrP);
  eGeo.setAttribute("color", eAttrC);
  const eMat = new LineBasicMaterial({ vertexColors: true });
  mats.push(eMat);
  const edgeLines = new LineSegments(eGeo, eMat);
  edgeLines.frustumCulled = false;
  scene.add(edgeLines);

  // ---- labels (DOM, aria-hidden) ----
  const labels: HTMLElement[] = [];
  const labelOp = new Float32Array(NN).fill(-1);
  for (let i = 0; i < NN; i++) {
    const el = document.createElement("span");
    el.className = i === 6 ? "gl gl-main" : i === 5 ? "gl gl-v" : "gl";
    const b = document.createElement("b");
    b.textContent = NAMES[i]!;
    el.append(b);
    if (SUB[i]) {
      const s = document.createElement("i");
      s.textContent = SUB[i]!;
      el.append(" ", s);
    }
    el.style.opacity = "0";
    labelsHost.append(el);
    labels.push(el);
  }

  // ---- state ----
  let W = 1;
  let H = 1;
  let dist = 20;
  let az = 0.3;
  let tAz = 0.3;
  let cs = -1;
  let cn = -1;
  let raf = 0;
  let last = 0;
  let active = false;
  const tmp = new Vector3();
  const look = new Vector3(0.1, 0.1, 0.1);

  function at(st: number, n: number): boolean {
    return cs > st || (cs === st && cn >= n);
  }

  function compute(): void {
    tShow.fill(0); tState.fill(0); tLane.fill(0); tRing.fill(-1); tEdge.fill(0);
    tShow[6] = 1;
    if (at(7, 2)) tState[6] = 1;
    if (at(8, 2)) tState[6] = 2;
    // planner
    if (at(2, 2)) { tShow[0] = 1; tState[0] = 1; }
    if (at(3, 10)) tState[0] = 2;
    // tasks appear with the plan
    const plan = [3, 4, 5, 6];
    for (let k = 0; k < 4; k++) {
      const idx = k === 0 ? 1 : k === 1 ? 2 : k === 2 ? 3 : 4;
      if (at(3, plan[k]!)) tShow[idx] = 1;
    }
    if (tShow[1]) tEdge[0] = 1;
    if (tShow[4]) tEdge[1] = 1;
    if (tShow[2]) tEdge[2] = 1;
    if (tShow[3]) tEdge[3] = 1;
    // worktrees
    if (at(4, 2)) tLane[0] = 1;
    if (at(4, 3)) tLane[3] = 1;
    if (at(5, 10)) { tLane[1] = 1; tLane[2] = 1; }
    // task states
    if (at(4, 5)) tState[1] = 1;
    if (at(4, 6)) tState[4] = 1;
    if (at(5, 4)) tState[1] = 3;
    if (at(5, 7)) tState[1] = 1;
    if (at(5, 10)) { tState[2] = 1; tState[3] = 1; }
    // gate rings
    if (at(5, 2)) { tRing[0] = 1; tRing[3] = 1; }
    if (at(5, 4)) tRing[0] = 3;
    if (at(5, 7)) tRing[0] = 1;
    if (at(5, 8)) tRing[0] = 2;
    if (at(5, 9)) tRing[3] = 2;
    if (at(5, 10)) { tRing[1] = 1; tRing[2] = 1; }
    if (at(6, 1)) { tRing[1] = 2; tRing[2] = 2; }
    // reviewer
    if (at(6, 2)) { tShow[5] = 1; tState[5] = 1; tEdge[4] = 1; tEdge[5] = 1; tEdge[6] = 1; }
    if (at(6, 3)) tState[1] = 2;
    if (at(6, 4)) tState[2] = 2;
    if (at(6, 5)) tState[3] = 2;
    if (at(6, 6)) tState[4] = 2;
    if (at(6, 7)) { tState[5] = 2; tEdge[7] = 1; }
    if (at(8, 2)) tState[5] = 2;
    if (cs >= 7) tEdge[7] = 1;
  }

  function applyLayout(f: boolean): void {
    flip = f;
    for (let i = 0; i < NN; i++) {
      // wide panels flow left to right; tall panels flow top to bottom
      PX[i] = f ? POS[i]![1] * 1.28 : POS[i]![0];
      PZ[i] = f ? POS[i]![0] : POS[i]![1];
      nodes[i]!.position.set(PX[i]!, Y, PZ[i]!);
    }
    for (let i = 0; i < 4; i++) {
      tiles[i]!.position.set(PX[i + 1]! + (f ? 0 : 0.2), 0, PZ[i + 1]! + (f ? 0.2 : 0));
      tiles[i]!.rotation.y = f ? Math.PI / 2 : 0;
      rings[i]!.position.set(PX[i + 1]!, 0.08, PZ[i + 1]!);
    }
    tAz = f ? 0.3 : 0.5;
  }

  function layout(): void {
    const w = box.clientWidth || 1;
    const h = box.clientHeight || 1;
    W = w; H = h;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    const t = Math.tan((camera.fov * Math.PI) / 360);
    const rv = flip ? 4.1 : h < 260 ? 3.1 : 4.4;
    const rh = flip ? 4.3 : 7.8;
    dist = Math.max(rv / t, rh / (t * camera.aspect));
    camera.updateProjectionMatrix();
    labelsHost.classList.toggle("tiny", w < 420);
    applyLayout(w / h < 1.25);
  }

  function place(): void {
    const el = 0.66;
    camera.position.set(
      look.x + dist * Math.sin(az) * Math.cos(el),
      look.y + dist * Math.sin(el),
      look.z + dist * Math.cos(az) * Math.cos(el),
    );
    camera.lookAt(look);
    camera.updateMatrixWorld();
  }

  let moving = false;
  let k = 1;
  function damp(cur: number, to: number): number {
    const d = to - cur;
    if (Math.abs(d) < 0.002) { if (d !== 0) moving = true; return to; }
    moving = true;
    return cur + d * k;
  }

  function stepAnim(rate: number): boolean {
    moving = false;
    k = rate;
    for (let i = 0; i < NN; i++) {
      appear[i] = damp(appear[i]!, tShow[i]!);
      const a = appear[i]!;
      const g = nodes[i]!;
      g.visible = a > 0.004;
      const sc = a * (2 - a); // ease out
      g.scale.setScalar(sc < 0.001 ? 0.001 : sc);
      const s = tState[i]!;
      const f = fill[i]!;
      const ec = edgeCol[i]!;
      const df = Math.abs(f.r - FILL[s]!.r) + Math.abs(f.g - FILL[s]!.g) + Math.abs(f.b - FILL[s]!.b);
      if (df > 0.004) { f.lerp(FILL[s]!, k); ec.lerp(LINE[s]!, k); moving = true; } else if (df > 0) { f.copy(FILL[s]!); ec.copy(LINE[s]!); }
      nodeMat[i]!.color.copy(f);
      nodeLine[i]!.color.copy(ec);
    }
    for (let i = 0; i < 4; i++) {
      laneA[i] = damp(laneA[i]!, tLane[i]!);
      const t = tiles[i]!;
      t.visible = laneA[i]! > 0.004;
      t.scale.x = Math.max(0.001, laneA[i]!);
      const rs = tRing[i]!;
      ringA[i] = damp(ringA[i]!, rs >= 0 ? 1 : 0);
      const r = rings[i]!;
      r.visible = ringA[i]! > 0.004;
      r.scale.setScalar(Math.max(0.001, ringA[i]!));
      if (rs >= 0) {
        const c = ringCur[i]!;
        const to = RING[rs]!;
        const d = Math.abs(c.r - to.r) + Math.abs(c.g - to.g) + Math.abs(c.b - to.b);
        if (d > 0.004) { c.lerp(to, k); moving = true; } else if (d > 0) c.copy(to);
        ringMat[i]!.color.copy(c);
      }
    }
    for (let e = 0; e < NE; e++) {
      const a = EDGES[e]![0];
      const b = EDGES[e]![1];
      eProg[e] = damp(eProg[e]!, tEdge[e]!);
      eLit[e] = damp(eLit[e]!, tState[a] === 2 ? 1 : 0);
      const p = eProg[e]!;
      const o = e * 6;
      ePos[o] = PX[a]!; ePos[o + 1] = Y; ePos[o + 2] = PZ[a]!;
      ePos[o + 3] = PX[a]! + (PX[b]! - PX[a]!) * p;
      ePos[o + 4] = Y;
      ePos[o + 5] = PZ[a]! + (PZ[b]! - PZ[a]!) * p;
      const l = 0.28 + 0.5 * eLit[e]!;
      eCol[o] = eCol[o + 3] = l; eCol[o + 1] = eCol[o + 4] = l; eCol[o + 2] = eCol[o + 5] = l + 0.03;
    }
    eAttrP.needsUpdate = true;
    eAttrC.needsUpdate = true;
    az = damp(az, tAz);
    return moving;
  }

  function project(): void {
    for (let i = 0; i < NN; i++) {
      const el = labels[i]!;
      const a = appear[i]!;
      const op = a > 0.6 ? 1 : 0;
      if (op !== labelOp[i]) { el.style.opacity = String(op); labelOp[i] = op; }
      if (op === 0) continue;
      tmp.set(PX[i]!, Y + 0.62, PZ[i]!).project(camera);
      el.style.transform = `translate3d(${((tmp.x * 0.5 + 0.5) * W).toFixed(1)}px,${((-tmp.y * 0.5 + 0.5) * H).toFixed(1)}px,0) translate(-50%,-100%)`;
    }
  }

  function draw(): void {
    place();
    renderer.render(scene, camera);
    project();
  }

  function frame(now: number): void {
    raf = 0;
    const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
    last = now;
    const mv = stepAnim(reduce ? 1 : 1 - Math.exp(-dt * 7));
    draw();
    if (mv && active) raf = requestAnimationFrame(frame);
  }

  function kick(): void {
    if (!active || raf) return;
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }

  compute();
  layout();
  stepAnim(1);
  draw();

  return {
    set(step, shown, p) {
      if (step !== cs || shown !== cn) { cs = step; cn = shown; compute(); }
      tAz = flip ? 0.34 - 0.3 * p : 0.5 - 0.35 * p;
      kick();
    },
    resize() { layout(); if (active && !raf) { raf = requestAnimationFrame(frame); } },
    setActive(v) {
      active = v;
      if (v) { kick(); } else if (raf) { cancelAnimationFrame(raf); raf = 0; }
    },
    dispose() {
      active = false;
      if (raf) cancelAnimationFrame(raf);
      geoms.forEach((g) => g.dispose());
      mats.forEach((m) => m.dispose());
      renderer.dispose();
      renderer.forceContextLoss();
    },
  };
}
