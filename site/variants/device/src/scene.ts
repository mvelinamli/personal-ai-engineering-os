import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import type { Lang } from "./i18n";

export interface SceneApi {
  setTarget(p: number, snap?: boolean): void;
  setActive(on: boolean): void;
  resize(w: number, h: number): void;
  setLang(lang: Lang): void;
  renderStatic(chapter: number, w: number, h: number): Promise<string>;
  firstFrame: Promise<void>;
  dispose(): void;
}

const SHOTS = ["ide", "run", "lab", "settings"] as const;

// ---- chapter keyframes -------------------------------------------------
interface KF {
  lid: number; rotY: number; el: number; dist: number; ty: number;
  sx: number; sy: number; power: number; layers: number; tex: number;
}
const KFS: KF[] = [
  { lid: 0.0, rotY: -0.55, el: 0.5, dist: 10.2, ty: 0.05, sx: 0.31, sy: 0.0, power: 0, layers: 0, tex: 0 },
  { lid: 1.84, rotY: 0.3, el: 0.1, dist: 9.6, ty: 0.95, sx: -0.3, sy: 0.0, power: 1, layers: 0, tex: 0 },
  { lid: 1.78, rotY: -1.0, el: 0.22, dist: 11.5, ty: 1.2, sx: 0.28, sy: 0.0, power: 1, layers: 1, tex: 1 },
  { lid: 1.7, rotY: 0.14, el: 0.05, dist: 8.0, ty: 1.05, sx: -0.3, sy: 0.0, power: 1, layers: 0, tex: 1 },
  { lid: 1.8, rotY: -0.28, el: 0.1, dist: 7.6, ty: 0.95, sx: 0.27, sy: 0.0, power: 1, layers: 0, tex: 2 },
  { lid: 1.9, rotY: 0.45, el: 0.2, dist: 9.6, ty: 0.9, sx: -0.3, sy: 0.0, power: 1, layers: 0, tex: 3 },
  { lid: 0.46, rotY: -0.78, el: 0.46, dist: 11.2, ty: 0.4, sx: 0.0, sy: -0.4, power: 0.55, layers: 0, tex: 0 },
];
export const CHAPTERS = KFS.length;

const sstep = (t: number): number => { const c = t < 0 ? 0 : t > 1 ? 1 : t; return c * c * (3 - 2 * c); };
const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

interface St extends KF { texB: number; mixB: number }
function evalState(P: number, out: St): void {
  const n = KFS.length;
  const pc = P < 0 ? 0 : P > n - 1 ? n - 1 : P;
  const i = Math.min(n - 2, Math.floor(pc));
  const f = pc - i;
  const a = KFS[i]!, b = KFS[i + 1]!;
  const t0 = i === 0 ? 0 : 0.4, t1 = i === 0 ? 0.6 : 1;
  const e = sstep((f - t0) / (t1 - t0));
  out.lid = lerp(a.lid, b.lid, e);
  out.rotY = lerp(a.rotY, b.rotY, e);
  out.el = lerp(a.el, b.el, e);
  out.dist = lerp(a.dist, b.dist, e);
  out.ty = lerp(a.ty, b.ty, e);
  out.sx = lerp(a.sx, b.sx, e);
  out.sy = lerp(a.sy, b.sy, e);
  out.layers = lerp(a.layers, b.layers, e);
  out.power = lerp(a.power, b.power, i === 0 ? sstep((e - 0.5) / 0.4) : e);
  out.tex = a.tex;
  out.texB = b.tex;
  out.mixB = a.tex === b.tex ? 0 : e;
}

// ---- procedural textures ----------------------------------------------
function canvasTex(w: number, h: number, draw: (c: CanvasRenderingContext2D) => void, srgb = true): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d")!);
  const t = new THREE.CanvasTexture(c);
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}
function rr(c: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  c.beginPath(); c.roundRect(x, y, w, h, r);
}

function deckTexture(): THREE.CanvasTexture {
  const PX = 640; // px per unit
  return canvasTex(2048, 1376, (c) => {
    c.clearRect(0, 0, 2048, 1376);
    const rows: number[][] = [
      Array(14).fill(1), Array(14).fill(1), Array(14).fill(1), Array(13).fill(1), Array(12).fill(1),
    ];
    const kx0 = 0.17 * PX, kw = 2.86 * PX;
    let y = 0.1 * PX;
    // function row (short)
    const rowsH = [0.11, 0.165, 0.165, 0.165, 0.165, 0.165];
    const gap = 0.022 * PX;
    const layout: number[][] = [Array(13).fill(1), ...rows, [1.3, 1, 1, 1, 5.6, 1, 1, 1.0]];
    layout.forEach((row, ri) => {
      const h = (rowsH[ri] ?? 0.165) * PX;
      const total = row.reduce((s, v) => s + v, 0);
      const unit = (kw - gap * (row.length - 1)) / total;
      let x = kx0;
      for (const wgt of row) {
        const w = unit * wgt;
        c.fillStyle = "#17181b";
        rr(c, x, y, w, h, 7); c.fill();
        c.strokeStyle = "rgba(255,255,255,0.07)"; c.lineWidth = 1.5;
        rr(c, x + 1, y + 1, w - 2, h - 2, 6); c.stroke();
        x += w + gap;
      }
      y += h + gap;
    });
    // speaker grilles left and right of keys
    c.fillStyle = "rgba(20,21,24,0.55)";
    for (let k = 0; k < 28; k++) {
      const yy = 0.12 * PX + k * 0.032 * PX;
      c.fillRect(0.045 * PX, yy, 0.06 * PX, 3);
      c.fillRect(3.095 * PX, yy, 0.06 * PX, 3);
    }
    // trackpad
    const tw = 1.18 * PX, th = 0.72 * PX;
    c.strokeStyle = "rgba(10,10,12,0.32)"; c.lineWidth = 3;
    rr(c, (2048 - tw) / 2, 1.37 * PX, tw, th, 16); c.stroke();
    c.strokeStyle = "rgba(255,255,255,0.22)"; c.lineWidth = 2;
    rr(c, (2048 - tw) / 2 + 3, 1.37 * PX + 3, tw, th, 16); c.stroke();
  });
}

function shadowTexture(): THREE.CanvasTexture {
  return canvasTex(512, 512, (c) => {
    c.clearRect(0, 0, 512, 512);
    c.shadowColor = "rgba(0,0,0,0.95)";
    c.shadowBlur = 46;
    c.shadowOffsetX = 2000;
    c.fillStyle = "#000";
    rr(c, 96 - 2000, 118, 320, 276, 26); c.fill();
  }, false);
}

function labelTexture(text: string): THREE.CanvasTexture {
  return canvasTex(512, 72, (c) => {
    c.clearRect(0, 0, 512, 72);
    c.fillStyle = "rgba(10,10,12,0.92)";
    rr(c, 2, 8, 508, 56, 28); c.fill();
    c.strokeStyle = "rgba(245,165,36,0.9)"; c.lineWidth = 3;
    rr(c, 3, 9, 506, 54, 27); c.stroke();
    c.fillStyle = "#f5a524";
    c.beginPath(); c.arc(38, 36, 8, 0, Math.PI * 2); c.fill();
    c.fillStyle = "#ededef";
    c.font = '600 30px -apple-system, "SF Pro Text", system-ui, sans-serif';
    c.textBaseline = "middle";
    c.fillText(text, 62, 38);
  });
}

function markTexture(): THREE.CanvasTexture {
  return canvasTex(256, 256, (c) => {
    c.clearRect(0, 0, 256, 256);
    c.strokeStyle = "#fff"; c.fillStyle = "#fff"; c.lineWidth = 12; c.lineCap = "round";
    rr(c, 28, 28, 200, 200, 52); c.stroke();
    // merge glyph: two branches joining
    c.lineWidth = 11;
    c.beginPath(); c.moveTo(96, 80); c.lineTo(96, 176); c.stroke();
    c.beginPath(); c.moveTo(96, 128); c.bezierCurveTo(96, 100, 160, 130, 160, 92); c.stroke();
    for (const [x, y] of [[96, 80], [96, 176], [160, 92]] as const) { c.beginPath(); c.arc(x, y, 15, 0, Math.PI * 2); c.fill(); }
  }, false);
}

// ---- scene -------------------------------------------------------------
export async function createScene(
  canvas: HTMLCanvasElement, base: string, lang: Lang, labels: (l: Lang) => string[],
): Promise<SceneApi> {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.setClearColor(0x000000, 0);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  const maxPR = () => Math.min(devicePixelRatio || 1, 2);
  renderer.setPixelRatio(maxPR());

  const scene = new THREE.Scene();
  const pm = new THREE.PMREMGenerator(renderer);
  const envScene = new RoomEnvironment();
  scene.environment = pm.fromScene(envScene, 0.035).texture;
  scene.environmentIntensity = 0.85;
  envScene.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose(); });
  pm.dispose();

  const camera = new THREE.PerspectiveCamera(28, 1.6, 0.1, 60);
  const rim = new THREE.DirectionalLight(0xffffff, 1.1);
  rim.position.set(-4, 5, -5);
  scene.add(rim);
  const key = new THREE.DirectionalLight(0xffffff, 0.5);
  key.position.set(4, 6, 5);
  scene.add(key);

  const envTex = scene.environment;
  const aniso = Math.min(8, renderer.capabilities.getMaxAnisotropy());

  // geometry sizes
  const W = 3.2, D = 2.15, BT = 0.085, LT = 0.052, LH = 2.1;
  const SW = 3.0, SH = 1.875;

  const alu = new THREE.MeshPhysicalMaterial({
    color: 0xc4c7cc, metalness: 1, roughness: 0.34, clearcoat: 0.18, clearcoatRoughness: 0.45,
  });
  const dark = new THREE.MeshStandardMaterial({ color: 0x0b0b0d, roughness: 0.5, metalness: 0.2 });

  const device = new THREE.Group();
  scene.add(device);

  const base_ = new THREE.Mesh(new RoundedBoxGeometry(W, BT, D, 5, 0.034), alu);
  base_.position.y = BT / 2;
  device.add(base_);

  const deckTex = deckTexture();
  deckTex.anisotropy = aniso;
  const deck = new THREE.Mesh(
    new THREE.PlaneGeometry(W, D),
    new THREE.MeshStandardMaterial({ map: deckTex, transparent: true, roughness: 0.92, metalness: 0.0, envMapIntensity: 0.1, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }),
  );
  (deck.material as THREE.MeshStandardMaterial).envMap = envTex;
  deck.rotation.x = -Math.PI / 2;
  deck.position.y = BT + 0.0006;
  device.add(deck);

  // hinge
  const hingeY = BT + LT / 2 - 0.004, hingeZ = -D / 2 + 0.035;
  const hinge = new THREE.Mesh(new THREE.CylinderGeometry(0.036, 0.036, W - 0.5, 20), dark);
  hinge.rotation.z = Math.PI / 2;
  hinge.position.set(0, hingeY, hingeZ);
  device.add(hinge);

  const lid = new THREE.Group();
  lid.position.set(0, hingeY, hingeZ);
  device.add(lid);
  const lidBody = new THREE.Mesh(new RoundedBoxGeometry(W, LT, LH, 5, 0.026), alu);
  lidBody.position.set(0, 0, LH / 2);
  lid.add(lidBody);

  const markTex = markTexture();
  const mark = new THREE.Mesh(
    new THREE.PlaneGeometry(0.34, 0.34),
    new THREE.MeshStandardMaterial({ color: 0xf2f3f5, metalness: 1, roughness: 0.12, alphaMap: markTex, transparent: true, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }),
  );
  mark.rotation.x = -Math.PI / 2;
  mark.position.set(0, LT / 2 + 0.0008, LH / 2);
  lid.add(mark);

  // bezel + screen (underside of the lid, facing local -y)
  const faceY = -LT / 2 - 0.0012;
  const bezel = new THREE.Mesh(new THREE.PlaneGeometry(SW + 0.05, SH + 0.05), new THREE.MeshBasicMaterial({ color: 0x050506 }));
  bezel.rotation.x = Math.PI / 2;
  bezel.position.set(0, faceY, LH / 2);
  lid.add(bezel);
  const cam = new THREE.Mesh(new THREE.CircleGeometry(0.014, 16), new THREE.MeshBasicMaterial({ color: 0x1c1d22 }));
  cam.rotation.x = Math.PI / 2;
  cam.position.set(0, faceY - 0.0005, LH / 2 + SH / 2 + 0.05);
  lid.add(cam);

  const texes: (THREE.Texture | null)[] = [null, null, null, null];
  const blank = new THREE.DataTexture(new Uint8Array([0, 0, 0, 255]), 1, 1);
  blank.needsUpdate = true;
  const loader = new THREE.TextureLoader();
  let curLang: Lang = lang;
  function loadTex(i: number, l: Lang): Promise<void> {
    return new Promise((res) => {
      loader.load(`${base}img/${SHOTS[i]}${l === "tr" ? "-tr" : ""}.webp`, (t) => {
        t.colorSpace = THREE.SRGBColorSpace;
        t.anisotropy = aniso;
        t.generateMipmaps = true;
        t.minFilter = THREE.LinearMipmapLinearFilter;
        if (l === curLang) { texes[i]?.dispose(); texes[i] = t; } else t.dispose();
        res();
      }, undefined, () => res());
    });
  }

  const mkScreen = (): THREE.Mesh => {
    const m = new THREE.Mesh(
      new THREE.PlaneGeometry(SW, SH),
      new THREE.MeshBasicMaterial({ map: blank, toneMapped: false, transparent: true }),
    );
    m.rotation.x = Math.PI / 2;
    return m;
  };
  const screenA = mkScreen(), screenB = mkScreen();
  screenA.position.set(0, faceY - 0.0016, LH / 2);
  screenB.position.set(0, faceY - 0.0021, LH / 2);
  lid.add(screenA, screenB);

  // glass sheen over the screen (static diagonal falloff, very subtle)
  const sheenTex = canvasTex(256, 160, (c) => {
    const g = c.createLinearGradient(0, 0, 256, 160);
    g.addColorStop(0, "rgba(255,255,255,0.0)");
    g.addColorStop(0.35, "rgba(255,255,255,0.07)");
    g.addColorStop(0.5, "rgba(255,255,255,0.0)");
    g.addColorStop(1, "rgba(255,255,255,0.0)");
    c.fillStyle = g; c.fillRect(0, 0, 256, 160);
  }, false);
  const sheen = new THREE.Mesh(new THREE.PlaneGeometry(SW, SH), new THREE.MeshBasicMaterial({ map: sheenTex, transparent: true, depthWrite: false, toneMapped: false }));
  sheen.rotation.x = Math.PI / 2;
  sheen.position.set(0, faceY - 0.0030, LH / 2);
  lid.add(sheen);

  // layered worktree copies (float out of the screen along its normal)
  const LAYERS = 3;
  const layerGroups: THREE.Group[] = [];
  const layerMats: THREE.MeshBasicMaterial[] = [];
  for (let i = 0; i < LAYERS; i++) {
    const g = new THREE.Group();
    const bk = new THREE.Mesh(new THREE.PlaneGeometry(SW + 0.06, SH + 0.06), new THREE.MeshBasicMaterial({ color: 0x3a3b41, transparent: true }));
    const mat = new THREE.MeshBasicMaterial({ map: blank, toneMapped: false, transparent: true });
    const sc = new THREE.Mesh(new THREE.PlaneGeometry(SW, SH), mat);
    sc.position.z = 0.002;
    g.add(bk, sc);
    g.rotation.x = Math.PI / 2;
    g.visible = false;
    lid.add(g);
    layerGroups.push(g);
    layerMats.push(mat, bk.material as THREE.MeshBasicMaterial);
  }
  // labels (index 0 = your repository, 1..3 = worktrees)
  const labelMeshes: THREE.Mesh[] = [];
  const labelMats: THREE.MeshBasicMaterial[] = [];
  function buildLabels(l: Lang): void {
    const names = labels(l);
    names.forEach((txt, i) => {
      let m = labelMeshes[i];
      const t = labelTexture(txt);
      if (!m) {
        const mat = new THREE.MeshBasicMaterial({ map: t, transparent: true, toneMapped: false, depthWrite: false, depthTest: false });
        m = new THREE.Mesh(new THREE.PlaneGeometry(1.12, 0.157), mat);
        m.renderOrder = 10; // always on top of the layer stack so no label is hidden by a front layer
        m.rotation.x = Math.PI / 2;
        m.visible = false;
        lid.add(m);
        labelMeshes[i] = m; labelMats[i] = mat;
      } else { labelMats[i]!.map?.dispose(); labelMats[i]!.map = t; labelMats[i]!.needsUpdate = true; }
    });
  }
  buildLabels(lang);

  // contact shadow (baked radial/blur texture, no shadow maps)
  const shadow = new THREE.Mesh(
    new THREE.PlaneGeometry(5.6, 5.6),
    new THREE.MeshBasicMaterial({ map: shadowTexture(), transparent: true, opacity: 0.8, depthWrite: false, toneMapped: false, color: 0x000000 }),
  );
  shadow.rotation.x = -Math.PI / 2;
  shadow.position.set(0, -0.004, 0.08);
  device.add(shadow);

  // ---- state application (no per-frame allocations) ----
  const st: St = { ...KFS[0]!, texB: 0, mixB: 0 };
  const LS = 0.52;
  const texAt = (i: number): THREE.Texture => texes[i] ?? blank;
  let stageW = 1, stageH = 1;
  let sizeFactor = 1;

  function apply(s: St): void {
    lid.rotation.x = -s.lid;
    device.rotation.y = s.rotY;
    const cy = Math.sin(s.el), cz = Math.cos(s.el);
    const d = s.dist * sizeFactor;
    camera.position.set(0, s.ty + d * cy, d * cz);
    camera.lookAt(0, s.ty, 0);
    camera.setViewOffset(stageW, stageH, -s.sx * stageW * 0.5, s.sy * stageH * 0.5, stageW, stageH);
    const pw = s.power;
    const ma = screenA.material as THREE.MeshBasicMaterial;
    const mb = screenB.material as THREE.MeshBasicMaterial;
    ma.map = texAt(s.tex); mb.map = texAt(s.texB);
    ma.color.setScalar(pw); mb.color.setScalar(pw);
    mb.opacity = s.mixB;
    screenB.visible = s.mixB > 0.001;
    sheen.visible = pw > 0.01;
    const L = s.layers;
    for (let i = 0; i < LAYERS; i++) {
      const g = layerGroups[i]!;
      const k = i + 1;
      g.visible = L > 0.003;
      g.position.set(0.1 * k * L, faceY - 0.004 - LS * k * L, LH / 2 + 0.1 * k * L);
      const m = layerMats[i * 2]!;
      m.map = texAt(s.mixB > 0.5 ? s.texB : s.tex); m.color.setScalar(pw);
      m.opacity = 1;
      (layerMats[i * 2 + 1]!).opacity = 1;
    }
    for (let i = 0; i < labelMeshes.length; i++) {
      const lm = labelMeshes[i]!;
      const k = i; // 0 = main screen
      lm.visible = L > 0.05;
      lm.position.set(-SW / 2 + 0.56 + 0.1 * k * L, faceY - 0.006 - LS * k * L, LH / 2 + SH / 2 + 0.1 * k * L + 0.16);
      labelMats[i]!.opacity = sstep((L - 0.5) / 0.5);
    }
    shadow.material.opacity = 0.55 + 0.25 * sstep(s.lid / 1.8);
  }

  let curP = 0, tgtP = 0, active = true, raf = 0, disposed = false, dirty = true;
  function draw(): void { evalState(curP, st); apply(st); renderer.render(scene, camera); }
  function tick(): void {
    raf = 0;
    if (disposed || !active) return;
    const diff = tgtP - curP;
    if (Math.abs(diff) > 0.0004) { curP += diff * 0.16; dirty = true; } else if (curP !== tgtP) { curP = tgtP; dirty = true; }
    if (dirty) { draw(); dirty = false; }
    if (Math.abs(tgtP - curP) > 0.0004) raf = requestAnimationFrame(tick);
  }
  const kick = (): void => { if (!raf && active && !disposed) raf = requestAnimationFrame(tick); };

  function setSize(w: number, h: number, pr: number): void {
    stageW = Math.max(1, w); stageH = Math.max(1, h);
    renderer.setPixelRatio(pr);
    renderer.setSize(stageW, stageH, false);
    camera.aspect = stageW / stageH;
    camera.updateProjectionMatrix();
    const asp = stageW / stageH;
    sizeFactor = Math.min(1.5, Math.max(1, 1.62 / asp));
  }

  // first texture before first frame
  await loadTex(0, curLang);
  const firstFrame = new Promise<void>((res) => { requestAnimationFrame(() => { draw(); res(); }); });
  for (let i = 1; i < SHOTS.length; i++) void loadTex(i, curLang).then(() => { dirty = true; kick(); });

  return {
    firstFrame,
    setTarget(p, snap) {
      tgtP = p;
      if (snap) curP = p;
      else if (Math.abs(p - curP) > 1.2) curP = p - Math.sign(p - curP) * 1.2; // fast scroll: skip the stale state, ease only the last stretch
      dirty = true; kick();
    },
    setActive(on) { active = on; if (on) { dirty = true; kick(); } },
    resize(w, h) { setSize(w, h, maxPR()); dirty = true; kick(); },
    setLang(l) {
      curLang = l;
      buildLabels(l);
      for (let i = 0; i < SHOTS.length; i++) void loadTex(i, l).then(() => { dirty = true; kick(); });
    },
    async renderStatic(ch, w, h) {
      await Promise.all(SHOTS.map((_, i) => texes[i] ? Promise.resolve() : loadTex(i, curLang)));
      const saveW = stageW, saveH = stageH;
      setSize(w, h, 1.5);
      evalState(ch === 0 ? 1 : ch, st);
      if (ch === 0) st.rotY = -0.42;
      st.sx = 0; st.sy = 0;
      if (ch === 6) { st.lid = 0.62; st.power = 0.8; st.el = 0.36; }
      sizeFactor = 0.66;
      apply(st);
      renderer.render(scene, camera);
      const url = canvas.toDataURL("image/webp", 0.9);
      setSize(saveW, saveH, maxPR());
      dirty = true;
      return url;
    },
    dispose() {
      disposed = true;
      if (raf) cancelAnimationFrame(raf);
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        m.geometry?.dispose();
        const mt = m.material as THREE.Material | THREE.Material[] | undefined;
        (Array.isArray(mt) ? mt : mt ? [mt] : []).forEach((x) => { (x as THREE.MeshBasicMaterial).map?.dispose(); x.dispose(); });
      });
      texes.forEach((t) => t?.dispose());
      blank.dispose(); (scene.environment as THREE.Texture | null)?.dispose();
      renderer.dispose();
    },
  };
}
