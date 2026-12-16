import {
  AmbientLight, BufferGeometry, Color, Float32BufferAttribute, Group, IcosahedronGeometry,
  Line, LineBasicMaterial, Mesh, MeshBasicMaterial, MeshStandardMaterial, PerspectiveCamera,
  PointLight, Scene, SphereGeometry, TorusGeometry, Vector3, WebGLRenderer, BoxGeometry,
  EdgesGeometry, LineSegments,
} from "three";

/** Main agent -> isolated worktree lanes -> gates -> merge. Purely decorative. */
export interface HeroScene { destroy(): void }

const LANES = 3;
const GATES = 4;
const X0 = -4.2;
const X1 = 4.6;

export function createHeroScene(canvas: HTMLCanvasElement, reducedMotion: boolean): HeroScene | null {
  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
  } catch {
    return null; // WebGL unavailable: the text equivalent remains.
  }
  renderer.setClearColor(0x000000, 0);

  const scene = new Scene();
  const camera = new PerspectiveCamera(42, 1, 0.1, 100);
  camera.position.set(-0.3, 0.6, 11);
  scene.add(new AmbientLight(0xffffff, 0.8));
  const light = new PointLight(0x7dd3fc, 40, 30);
  light.position.set(-3, 4, 6);
  scene.add(light);

  const disposables: { dispose(): void }[] = [];
  const track = <T extends { dispose(): void }>(o: T): T => (disposables.push(o), o);
  const root = new Group();
  scene.add(root);

  const cyan = new Color("#38bdf8");
  const violet = new Color("#a78bfa");
  const green = new Color("#4ade80");
  const dim = new Color("#334155");

  // Main agent
  const coreGeo = track(new IcosahedronGeometry(0.85, 1));
  const coreMat = track(new MeshStandardMaterial({ color: violet, emissive: violet, emissiveIntensity: 0.5, wireframe: true }));
  const core = new Mesh(coreGeo, coreMat);
  core.position.set(X0 - 1.2, 0, 0);
  root.add(core);
  const innerGeo = track(new IcosahedronGeometry(0.42, 0));
  const innerMat = track(new MeshBasicMaterial({ color: violet }));
  core.add(new Mesh(innerGeo, innerMat));

  // Lanes (worktrees)
  const laneY = [1.9, 0, -1.9];
  const laneZ = [-0.6, 0.3, -0.2];
  const lineMat = track(new LineBasicMaterial({ color: dim }));
  const gateGeo = track(new EdgesGeometry(new BoxGeometry(0.34, 0.34, 0.34)));
  const gateMat = track(new LineBasicMaterial({ color: cyan }));
  const mergeGeo = track(new TorusGeometry(0.34, 0.07, 10, 28));
  const merges: { mat: MeshStandardMaterial; flash: number }[] = [];
  const gateMeshes: LineSegments[] = [];

  for (let l = 0; l < LANES; l++) {
    const y = laneY[l]!;
    const z = laneZ[l]!;
    const geo = track(new BufferGeometry());
    geo.setAttribute("position", new Float32BufferAttribute([X0, y, z, X1, y, z], 3));
    root.add(new Line(geo, lineMat));
    // branch from core
    const bg = track(new BufferGeometry());
    bg.setAttribute("position", new Float32BufferAttribute([core.position.x, 0, 0, X0, y, z], 3));
    root.add(new Line(bg, lineMat));
    for (let g = 0; g < GATES; g++) {
      const gm = new LineSegments(gateGeo, gateMat);
      gm.position.set(X0 + ((g + 1) / (GATES + 1)) * (X1 - X0), y, z);
      root.add(gm);
      gateMeshes.push(gm);
    }
    const mm = track(new MeshStandardMaterial({ color: dim, emissive: green, emissiveIntensity: 0 }));
    const merge = new Mesh(mergeGeo, mm);
    merge.position.set(X1 + 0.5, y, z);
    root.add(merge);
    merges.push({ mat: mm, flash: 0 });
  }

  // Pulses
  const pulseGeo = track(new SphereGeometry(0.11, 12, 12));
  const pulseMat = track(new MeshBasicMaterial({ color: cyan }));
  const PER_LANE = 3;
  const pulses: { mesh: Mesh; lane: number; offset: number }[] = [];
  for (let l = 0; l < LANES; l++) {
    for (let p = 0; p < PER_LANE; p++) {
      const mesh = new Mesh(pulseGeo, pulseMat);
      root.add(mesh);
      pulses.push({ mesh, lane: l, offset: p / PER_LANE + l * 0.17 });
    }
  }

  const SPEED = 0.07; // lane traversals per second
  const tmp = new Vector3();
  function place(t: number): void {
    for (const p of pulses) {
      const k = (((t * SPEED + p.offset) % 1) + 1) % 1;
      const y = laneY[p.lane]!;
      const z = laneZ[p.lane]!;
      const startX = core.position.x;
      if (k < 0.12) {
        const f = k / 0.12;
        tmp.set(startX + (X0 - startX) * f, y * f, z * f);
      } else {
        const f = (k - 0.12) / 0.88;
        tmp.set(X0 + (X1 + 0.5 - X0) * f, y, z);
        if (f > 0.97) merges[p.lane]!.flash = 1;
      }
      p.mesh.position.copy(tmp);
    }
  }

  let width = 0;
  let height = 0;
  function resize(): void {
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (w === width && h === height) return;
    width = w;
    height = h;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / Math.max(h, 1);
    // fit the full diagram width (about 12.5 units) for any aspect
    camera.position.z = Math.max(11, 17.5 / camera.aspect);
    camera.updateProjectionMatrix();
  }

  let px = 0;
  let py = 0;
  const onPointer = (e: PointerEvent): void => {
    px = (e.clientX / window.innerWidth - 0.5) * 2;
    py = (e.clientY / window.innerHeight - 0.5) * 2;
  };

  let raf = 0;
  let last = performance.now();
  let t = reducedMotion ? 6 : 0;
  let running = false;
  let inView = true;

  function frame(now: number): void {
    const dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    if (!reducedMotion) {
      t += dt;
      core.rotation.y += dt * 0.5;
      core.rotation.x += dt * 0.2;
      root.rotation.y += (px * 0.18 - root.rotation.y) * 0.05;
      root.rotation.x += (py * 0.1 - root.rotation.x) * 0.05;
      gateMeshes.forEach((g, i) => { g.rotation.y = t * 0.6 + i; g.rotation.x = t * 0.3; });
    }
    place(t);
    for (const m of merges) {
      m.flash = Math.max(0, m.flash - dt * 1.4);
      m.mat.emissiveIntensity = m.flash * 1.6;
      m.mat.color.copy(dim).lerp(green, m.flash);
    }
    resize();
    renderer.render(scene, camera);
    if (running && !reducedMotion) raf = requestAnimationFrame(frame);
  }

  function start(): void {
    if (running || reducedMotion) return;
    running = true;
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }
  function stop(): void {
    running = false;
    cancelAnimationFrame(raf);
  }
  const onVis = (): void => (document.hidden || !inView ? stop() : start());

  const ro = new ResizeObserver(() => { resize(); if (reducedMotion || !running) frame(performance.now()); });
  ro.observe(canvas);
  document.addEventListener("visibilitychange", onVis);
  if (!reducedMotion) window.addEventListener("pointermove", onPointer, { passive: true });

  // Pause when scrolled out of view
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) { inView = e.isIntersecting; if (inView && !document.hidden) start(); else stop(); }
  });
  io.observe(canvas);

  resize();
  frame(performance.now()); // first frame; static when reduced motion
  if (!reducedMotion && !document.hidden) start();

  return {
    destroy(): void {
      stop();
      ro.disconnect();
      io.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("pointermove", onPointer);
      disposables.forEach((d) => d.dispose());
      (scene.children as unknown[]).length = 0;
      renderer.dispose();
    },
  };
}
