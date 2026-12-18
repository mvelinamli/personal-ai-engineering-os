import {
  AmbientLight,
  CanvasTexture,
  Color,
  DirectionalLight,
  ExtrudeGeometry,
  Group,
  HemisphereLight,
  LinearFilter,
  LinearMipmapLinearFilter,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  Scene,
  Shape,
  ShaderMaterial,
  SRGBColorSpace,
  Texture,
  TextureLoader,
  Vector3,
  Vector4,
  WebGLRenderer,
} from "three";

/* ------------------------------------------------------------------ *
 * The real app screenshots, floating in space. Scroll drives a camera
 * through them. Screenshots are 1600x1000; world size is 16 x 10 units.
 * ------------------------------------------------------------------ */

type Rect = [number, number, number, number]; // image px: x0, y0, x1, y1
const IMG_W = 1600;
const IMG_H = 1000;
const WU = 16;
const HU = 10;

interface Chap {
  win: number; // index into WINDOWS (-1: finale, whole constellation)
  frame: Rect; // what the camera fits into the free area
  focus?: Rect; // what stays sharp, the rest of the window recedes
  dim?: number;
  yaw: number;
  pitch: number;
  margin?: number; // extra air around the frame
  spread?: number; // worktree layers, 0..1
  capShift: boolean; // leave room for the caption column
  shiftY?: number; // fraction of the viewport height
  pad?: [number, number, number, number, number]; // local cx, cy, cz, w, h overrides (world units)
}

const WINDOWS: { img: string; pos: [number, number, number] }[] = [
  { img: "ide", pos: [0, 0, 0] },
  { img: "lab", pos: [15, -1.6, -9] },
  { img: "run", pos: [30, 0, -18] },
  { img: "lab", pos: [45, -1.6, -27] },
  { img: "settings", pos: [60, 0, -36] },
];

const FULL: Rect = [0, 0, IMG_W, IMG_H];
export const CHAPTERS: Chap[] = [
  { win: 0, frame: FULL, yaw: -0.2, pitch: 0.07, capShift: false, shiftY: 0.4, margin: 1.0 },
  { win: 0, frame: [1000, -10, 1700, 385], focus: [1135, 45, 1590, 330], dim: 0.95, yaw: -0.2, pitch: 0.05, capShift: true },
  { win: 0, frame: FULL, yaw: -0.62, pitch: 0.2, capShift: true, spread: 1, pad: [2.6, 1.6, -4.2, 21, 12.4], margin: 1.0 },
  { win: 1, frame: [340, 70, 1135, 690], focus: [373, 232, 1102, 664], dim: 0.95, yaw: -0.14, pitch: 0.05, capShift: true },
  { win: 2, frame: [340, 95, 1140, 640], focus: [373, 160, 1102, 624], dim: 0.95, yaw: -0.14, pitch: 0.06, capShift: true },
  { win: 3, frame: [340, 40, 1140, 560], focus: [373, 90, 1102, 215], dim: 0.95, yaw: -0.14, pitch: 0.05, capShift: true },
  { win: 4, frame: [340, 80, 1140, 640], focus: [373, 160, 1102, 285], dim: 0.95, yaw: -0.14, pitch: 0.05, capShift: true },
  { win: -1, frame: FULL, yaw: -0.05, pitch: 0.12, capShift: false, shiftY: -0.2 },
];

const PAPER = "#f4f5f7";
const ACCENT = "#0b7d49";

const SCREEN_VERT = /* glsl */ `
varying vec2 vUv;
void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`;

const SCREEN_FRAG = /* glsl */ `
uniform sampler2D uMap;
uniform float uOpacity;
uniform float uDim;
uniform float uFade;
uniform vec4 uFocus;
uniform vec3 uPaper;
uniform vec3 uAccent;
varying vec2 vUv;
float rr(vec2 p, vec2 b, float r){ vec2 q = abs(p) - b + r; return length(max(q,0.0)) + min(max(q.x,q.y),0.0) - r; }
void main(){
  vec2 s = vec2(16.0, 10.0);
  float d = rr((vUv - 0.5) * s, vec2(8.0, 5.0), 0.3);
  float aa = max(fwidth(d), 1e-4);
  float a = 1.0 - smoothstep(-aa, aa, d);
  vec3 c = texture2D(uMap, vUv).rgb;
  if (uDim > 0.002) {
    vec2 fc = (uFocus.xy + uFocus.zw) * 0.5;
    vec2 fh = (uFocus.zw - uFocus.xy) * 0.5 * s;
    float fd = rr((vUv - fc) * s, fh, 0.14);
    float fa = max(fwidth(fd), 1e-4);
    float inside = 1.0 - smoothstep(-fa, fa * 1.5, fd);
    float ring = 1.0 - smoothstep(0.0, fa * 1.1, abs(fd - fa * 4.0) - fa * 1.1);
    c = mix(c, uPaper, uDim * (1.0 - inside));
    c = mix(c, uAccent, ring * min(1.0, uDim * 1.6));
  }
  c = mix(c, uPaper, uFade);
  gl_FragColor = vec4(c, a * uOpacity);
  #include <colorspace_fragment>
}`;

interface Win {
  group: Group;
  screen: Mesh;
  mat: ShaderMaterial;
  bezel: Mesh;
  bezelMat: MeshStandardMaterial;
  shadow: Mesh;
  shadowMat: MeshBasicMaterial;
  img: string;
  base: Vector3;
}

export interface SceneApi {
  ready: Promise<void>;
  setProgress(p: number): void;
  setLang(lang: "en" | "tr"): void;
  resize(capPx: number, heroBottom: number): void;
  setActive(on: boolean): void;
  dispose(): void;
}

export function createScene(canvas: HTMLCanvasElement, tagsEl: HTMLElement, lang0: "en" | "tr"): SceneApi {
  const renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.setClearColor(0x000000, 0);
  const scene = new Scene();
  const camera = new PerspectiveCamera(26, 1, 4, 300);
  const fovT = Math.tan((camera.fov * Math.PI) / 360);
  const maxAniso = renderer.capabilities.getMaxAnisotropy();

  scene.add(new HemisphereLight(0xffffff, 0xb9bdc6, 1.15));
  scene.add(new AmbientLight(0xffffff, 0.2));
  const sun = new DirectionalLight(0xffffff, 1.9);
  sun.position.set(-6, 12, 14);
  scene.add(sun);

  // ---- shared geometry and the baked soft shadow ----
  const screenGeo = new PlaneGeometry(WU, HU);
  const bezelShape = new Shape();
  {
    const w = WU / 2 + 0.07, h = HU / 2 + 0.07, r = 0.37;
    bezelShape.moveTo(-w + r, -h);
    bezelShape.lineTo(w - r, -h);
    bezelShape.quadraticCurveTo(w, -h, w, -h + r);
    bezelShape.lineTo(w, h - r);
    bezelShape.quadraticCurveTo(w, h, w - r, h);
    bezelShape.lineTo(-w + r, h);
    bezelShape.quadraticCurveTo(-w, h, -w, h - r);
    bezelShape.lineTo(-w, -h + r);
    bezelShape.quadraticCurveTo(-w, -h, -w + r, -h);
  }
  const bezelGeo = new ExtrudeGeometry(bezelShape, { depth: 0.18, bevelEnabled: false, curveSegments: 10 });
  const SH_W = 26, SH_H = 19;
  const shadowGeo = new PlaneGeometry(SH_W, SH_H);
  const shadowTex = makeShadowTexture(SH_W, SH_H);

  const paper = new Color(PAPER);
  const accent = new Color(ACCENT);

  const wins: Win[] = [];
  const layers: Win[] = []; // extra worktree layers (copies of window 0)

  function makeWin(img: string, base: [number, number, number]): Win {
    const group = new Group();
    const mat = new ShaderMaterial({
      uniforms: {
        uMap: { value: null },
        uOpacity: { value: 0 },
        uDim: { value: 0 },
        uFade: { value: 0 },
        uFocus: { value: new Vector4(0, 0, 1, 1) },
        uPaper: { value: paper },
        uAccent: { value: accent },
      },
      vertexShader: SCREEN_VERT,
      fragmentShader: SCREEN_FRAG,
      transparent: true,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    const screen = new Mesh(screenGeo, mat);
    screen.position.z = 0.03;
    const bezelMat = new MeshStandardMaterial({ color: 0xdfe1e6, roughness: 0.42, metalness: 0.25, transparent: true, opacity: 0 });
    const bezel = new Mesh(bezelGeo, bezelMat);
    bezel.position.z = -0.16;
    const shadowMat = new MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false, opacity: 0 });
    const shadow = new Mesh(shadowGeo, shadowMat);
    shadow.position.set(0.25, -1.15, -0.45);
    group.add(shadow, bezel, screen);
    group.position.set(base[0], base[1], base[2]);
    group.visible = false;
    scene.add(group);
    return { group, screen, mat, bezel, bezelMat, shadow, shadowMat, img, base: new Vector3(base[0], base[1], base[2]) };
  }

  for (const w of WINDOWS) wins.push(makeWin(w.img, w.pos));
  for (let i = 0; i < 3; i++) layers.push(makeWin("ide", [0, 0, 0]));

  // ---- textures ----
  const loader = new TextureLoader();
  const texCache = new Map<string, Texture>();
  let lang = lang0;
  let loadToken = 0;
  let resolveReady: () => void = () => {};
  const ready = new Promise<void>((r) => { resolveReady = r; });
  let firstReady = false;

  function loadTex(name: string): Promise<Texture> {
    const url = `./img/${name}${lang === "tr" ? "-tr" : ""}.webp`;
    return new Promise((res, rej) => {
      loader.load(url, (t) => {
        t.colorSpace = SRGBColorSpace;
        t.generateMipmaps = true;
        t.minFilter = LinearMipmapLinearFilter;
        t.magFilter = LinearFilter;
        t.anisotropy = maxAniso;
        res(t);
      }, undefined, rej);
    });
  }

  async function loadAll(): Promise<void> {
    const token = ++loadToken;
    const names = ["ide", "lab", "run", "settings"];
    const next = new Map<string, Texture>();
    // ide first so the hero appears at once, the rest follows
    for (const n of names) {
      try {
        next.set(n, await loadTex(n));
      } catch { /* missing image: window stays hidden */ }
      if (token !== loadToken) { next.forEach((t) => t.dispose()); return; }
      const t = next.get(n);
      if (t) {
        for (const w of [...wins, ...layers]) if (w.img === n) w.mat.uniforms.uMap!.value = t;
        const old = texCache.get(n);
        texCache.set(n, t);
        if (old && old !== t) old.dispose();
      }
      if (n === "ide" && !firstReady) { firstReady = true; dirty = true; resolveReady(); }
      dirty = true;
    }
  }

  // ---- camera poses ----
  let vw = 1, vh = 1, capPx = 0, heroBottom = 0;
  const posK: Vector3[] = CHAPTERS.map(() => new Vector3());
  const tgtK: Vector3[] = CHAPTERS.map(() => new Vector3());
  const shxK = new Float32Array(CHAPTERS.length);
  const shyK = new Float32Array(CHAPTERS.length);
  const winPos = (i: number): Vector3 => wins[i]!.base;

  function buildPoses(): void {
    const aspect = vw / vh;
    CHAPTERS.forEach((c, k) => {
      let cx: number, cy: number, cz = 0, fw: number, fh: number;
      let base: Vector3;
      if (c.win >= 0) {
        base = winPos(c.win);
        const [x0, y0, x1, y1] = c.frame;
        cx = ((x0 + x1) / 2 / IMG_W - 0.5) * WU;
        cy = (0.5 - (y0 + y1) / 2 / IMG_H) * HU;
        fw = ((x1 - x0) / IMG_W) * WU;
        fh = ((y1 - y0) / IMG_H) * HU;
        if (c.pad) { cx = c.pad[0]; cy = c.pad[1]; cz = c.pad[2]; fw = c.pad[3]; fh = c.pad[4]; }
      } else {
        // finale: the whole constellation
        const a = WINDOWS[0]!.pos, b = WINDOWS[WINDOWS.length - 1]!.pos;
        base = tmpBase.set((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2);
        cx = -3.5;
        cy = 0;
        cz = 0;
        fw = Math.abs(b[0] - a[0]) + WU;
        fh = HU + 6;
      }
      const m = c.margin ?? 1.06;
      const useW = c.capShift ? Math.max(0.4, (vw - capPx) / vw) * 0.94 : 0.9;
      let useH = c.shiftY !== undefined ? 0.56 : 0.84;
      let shy = (c.shiftY ?? 0) * vh;
      if (k === 0) {
        // the app window starts right under the hero copy and is allowed to run off the bottom
        const top = heroBottom + 30;
        useH = Math.min(0.58, Math.max(0.3, ((vh - top) * 1.2) / vh));
        shy = top - vh / 2 + (useH * vh) / 2;
      }
      const dH = (fh * m) / (2 * fovT * useH);
      const dW = (fw * m) / (2 * fovT * aspect * useW);
      let d = Math.max(dH, dW);
      if (c.win < 0) d *= 1.04; // the cascade recedes, so the footprint is shorter than its width
      const cp = Math.cos(c.pitch);
      posK[k]!.set(
        base.x + cx + d * Math.sin(c.yaw) * cp,
        base.y + cy + d * Math.sin(c.pitch),
        base.z + cz + d * Math.cos(c.yaw) * cp,
      );
      tgtK[k]!.set(base.x + cx, base.y + cy, base.z + cz);
      shxK[k] = c.capShift ? capPx / 2 : 0;
      shyK[k] = shy;
    });
  }
  const tmpBase = new Vector3();

  // ---- per-frame state ----
  let pT = 0, pS = 0, dirty = true, active = true, raf = 0, last = 0, disposed = false;
  const tmpV = new Vector3();
  const tmpT = new Vector3();
  const tmpP = new Vector3();
  const focusTmp = new Vector4();

  const tags = Array.from(tagsEl.querySelectorAll<HTMLElement>("[data-layer]"));
  const tagW = new Float32Array(tags.length);
  function measureTags(): void { tags.forEach((t, i) => { tagW[i] = t.offsetWidth + 24; }); }

  function chapterWeight(k: number, p: number): number {
    const w = 1 - Math.abs(p - k);
    return w > 0 ? w : 0;
  }

  function frame(): void {
    const p = pS;
    const i = Math.min(CHAPTERS.length - 2, Math.max(0, Math.floor(p)));
    const u = Math.min(1, Math.max(0, p - i));
    // dolly out a little mid-flight so a long move reads as a flight, not a slide
    const pull = i >= 0 ? Math.sin(u * Math.PI) : 0;
    const a = posK[i]!, b = posK[i + 1]!;
    const dist = a.distanceTo(b);
    tmpP.lerpVectors(a, b, u);
    tmpT.lerpVectors(tgtK[i]!, tgtK[i + 1]!, u);
    const cross = CHAPTERS[i]!.win !== CHAPTERS[i + 1]!.win;
    if (cross) {
      tmpV.subVectors(tmpP, tmpT).normalize();
      tmpP.addScaledVector(tmpV, pull * Math.min(10, dist * 0.18));
    }
    camera.position.copy(tmpP);
    camera.lookAt(tmpT);
    const sx = shxK[i]! + (shxK[i + 1]! - shxK[i]!) * u;
    const sy = shyK[i]! + (shyK[i + 1]! - shyK[i]!) * u;
    camera.setViewOffset(vw, vh, -sx, -sy, vw, vh);

    // spread of worktree layers
    let spread = 0;
    for (let k = 0; k < CHAPTERS.length; k++) spread += chapterWeight(k, p) * (CHAPTERS[k]!.spread ?? 0);
    spread = Math.min(1, spread);

    // window opacity, focus rect and dim
    for (let wi = 0; wi < wins.length; wi++) {
      const w = wins[wi]!;
      let op = 0, dim = 0, fw = 0;
      focusTmp.set(0, 0, 0, 0);
      for (let k = 0; k < CHAPTERS.length; k++) {
        const c = CHAPTERS[k]!;
        const wt = chapterWeight(k, p);
        if (wt === 0) continue;
        if (c.win === wi || c.win < 0) {
          op += wt;
          if (c.win === wi && c.focus && c.dim) {
            const f = c.focus, P = 12; // a little air between content and the highlight ring
            focusTmp.x += ((f[0] - P) / IMG_W) * wt; focusTmp.y += (1 - (f[3] + P) / IMG_H) * wt;
            focusTmp.z += ((f[2] + P) / IMG_W) * wt; focusTmp.w += (1 - (f[1] - P) / IMG_H) * wt;
            dim += c.dim * wt; fw += wt;
          }
        }
      }
      op = Math.min(1, op);
      // eased fade so crossing windows dissolve instead of popping
      const eo = op * op * (3 - 2 * op);
      w.group.visible = eo > 0.003 && !!w.mat.uniforms.uMap!.value;
      w.mat.uniforms.uOpacity!.value = eo;
      const keep = 1 - 0.95 * Math.min(1, dim / 0.9); // rim and shadow recede with the screen
      w.bezelMat.opacity = eo * keep;
      w.shadowMat.opacity = 0.3 * eo * keep;
      if (fw > 0) {
        const uf = w.mat.uniforms.uFocus!.value as Vector4;
        uf.set(focusTmp.x / fw, focusTmp.y / fw, focusTmp.z / fw, focusTmp.w / fw);
      }
      w.mat.uniforms.uDim!.value = dim;
    }

    // worktree layers behind window 0
    const w0 = wins[0]!;
    for (let li = 0; li < layers.length; li++) {
      const l = layers[li]!;
      const n = li + 1;
      const op = spread * w0.mat.uniforms.uOpacity!.value;
      l.group.visible = spread > 0.01 && op > 0.003 && !!l.mat.uniforms.uMap!.value;
      if (!l.group.visible) continue;
      l.group.position.set(w0.base.x + 1.7 * n * spread, w0.base.y + 0.95 * n * spread, w0.base.z - 2.7 * n * spread);
      l.mat.uniforms.uOpacity!.value = op;
      l.mat.uniforms.uFade!.value = 0.1 + 0.2 * n;
      l.bezelMat.opacity = op;
      l.shadowMat.opacity = 0.3 * op;
    }
    // the front window of the stack is the user's own repository, labelled; layers are worktrees
    for (let ti = 0; ti < tags.length; ti++) {
      const el = tags[ti]!;
      const o = spread > 0.72 ? (spread - 0.72) / 0.28 : 0;
      if (o <= 0) { if (el.dataset.on !== "0") { el.style.opacity = "0"; el.dataset.on = "0"; } continue; }
      const n = ti; // 0 = repo (front), 1..3 = layers
      const gx = w0.base.x + 1.7 * n * spread + WU / 2 + 0.2;
      const gy = w0.base.y + 0.95 * n * spread + HU / 2 - 0.35;
      const gz = w0.base.z - 2.7 * n * spread;
      tmpV.set(gx, gy, gz).project(camera);
      el.style.opacity = String(o);
      el.dataset.on = "1";
      const tx = Math.min((tmpV.x * 0.5 + 0.5) * vw, vw - tagW[ti]! - 6);
      el.style.transform = `translate3d(${tx.toFixed(1)}px,${((-tmpV.y * 0.5 + 0.5) * vh).toFixed(1)}px,0)`;
    }
    renderer.render(scene, camera);
  }

  function loop(t: number): void {
    raf = 0;
    if (disposed || !active) return;
    const dt = Math.min(0.1, last ? (t - last) / 1000 : 0.016);
    last = t;
    const diff = pT - pS;
    if (Math.abs(diff) > 0.0004) {
      pS += diff * (1 - Math.exp(-dt * 7.5));
      dirty = true;
    } else if (diff !== 0) {
      pS = pT;
      dirty = true;
    }
    if (dirty) { dirty = false; frame(); raf = requestAnimationFrame(loop); } else { last = 0; }
  }
  function kick(): void { if (!raf && active && !disposed) raf = requestAnimationFrame(loop); }

  const api: SceneApi = {
    ready,
    setProgress(p) { pT = p; kick(); },
    setLang(l) { if (l === lang) return; lang = l; void loadAll(); requestAnimationFrame(measureTags); },
    resize(cap, hb) {
      heroBottom = hb;
      vw = Math.max(1, canvas.clientWidth);
      vh = Math.max(1, canvas.clientHeight);
      capPx = cap;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      renderer.setPixelRatio(dpr);
      renderer.setSize(vw, vh, false);
      camera.aspect = vw / vh;
      camera.updateProjectionMatrix();
      buildPoses();
      measureTags();
      dirty = true;
      kick();
    },
    setActive(on) {
      active = on;
      if (on) { last = 0; dirty = true; kick(); }
    },
    dispose() {
      disposed = true;
      cancelAnimationFrame(raf);
      texCache.forEach((t) => t.dispose());
      screenGeo.dispose(); bezelGeo.dispose(); shadowGeo.dispose(); shadowTex.dispose();
      for (const w of [...wins, ...layers]) { w.mat.dispose(); w.bezelMat.dispose(); w.shadowMat.dispose(); }
      renderer.dispose();
    },
  };

  void loadAll();
  return api;
}

/** Soft contact + ambient shadow baked once into a canvas (no per-frame cost). */
function makeShadowTexture(sw: number, sh: number): CanvasTexture {
  const W = 512, H = Math.round((W * sh) / sw);
  const cv = document.createElement("canvas");
  cv.width = W; cv.height = H;
  const g = cv.getContext("2d")!;
  const rw = (WU / sw) * W, rh = (HU / sh) * H;
  const x = (W - rw) / 2, y = (H - rh) / 2;
  const draw = (blur: number, alpha: number, dy: number, grow: number): void => {
    g.save();
    g.shadowColor = `rgba(18,22,36,${alpha})`;
    g.shadowBlur = blur;
    g.shadowOffsetX = 2000;
    g.shadowOffsetY = dy;
    g.fillStyle = "#000";
    g.beginPath();
    g.roundRect(x - 2000 - grow, y - grow, rw + grow * 2, rh + grow * 2, 18 + grow);
    g.fill();
    g.restore();
  };
  draw(58, 0.55, 14, 6); // wide ambient
  draw(14, 0.4, 5, 0); // tight contact
  const t = new CanvasTexture(cv);
  t.colorSpace = SRGBColorSpace;
  return t;
}
