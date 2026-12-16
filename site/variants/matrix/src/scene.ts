import {
  BufferAttribute, BufferGeometry, DataTexture, FloatType, NearestFilter, PerspectiveCamera,
  Points, RGBAFormat, Scene, ShaderMaterial, WebGLRenderer,
} from "three";
import { buildForms, N, TEX_H, TEX_W } from "./forms";

const VERT = /* glsl */ `
uniform highp sampler2D uTex;
uniform float uA, uB, uMix, uYaw, uPitch, uCell;
uniform vec2 uRes;
varying float vRed;
varying float vBack;
varying float vRad;
varying float vPS;

vec3 rot(vec3 v) {
  float cy = cos(uYaw), sy = sin(uYaw);
  v = vec3(v.x * cy + v.z * sy, v.y, -v.x * sy + v.z * cy);
  float cp = cos(uPitch), sp = sin(uPitch);
  return vec3(v.x, v.y * cp - v.z * sp, v.y * sp + v.z * cp);
}

void main() {
  int id = int(position.x + 0.5);
  float r = position.y;
  float r2 = position.z;
  ivec2 c = ivec2(id & 1023, id >> 10);
  int ra = int(uA + 0.5) * 32;
  int rb = int(uB + 0.5) * 32;
  vec4 pa = texelFetch(uTex, ivec2(c.x, ra + c.y), 0);
  vec4 na = texelFetch(uTex, ivec2(c.x, ra + 16 + c.y), 0);
  vec4 pb = texelFetch(uTex, ivec2(c.x, rb + c.y), 0);
  vec4 nb = texelFetch(uTex, ivec2(c.x, rb + 16 + c.y), 0);
  float e = smoothstep(r * 0.55, r * 0.55 + 0.45, uMix);
  vec3 p = mix(pa.xyz, pb.xyz, e);
  vec3 scatter = normalize(vec3(r - 0.5, r2 - 0.5, fract(r * 7.3 + r2 * 3.1) - 0.5) + 1e-4);
  p += scatter * sin(3.14159265 * e) * 0.32;
  vec3 n = rot(normalize(mix(na.xyz, nb.xyz, e) + 1e-4));
  vRed = mix(pa.w, pb.w, e);

  vec4 clip = projectionMatrix * modelViewMatrix * vec4(rot(p), 1.0);
  vec2 px = (clip.xy / clip.w * 0.5 + 0.5) * uRes;
  vec2 snapped = (floor(px / uCell) + 0.5) * uCell;
  gl_Position = vec4((snapped / uRes * 2.0 - 1.0) * clip.w, clip.z, clip.w);

  float lam = dot(n, normalize(vec3(-0.45, 0.55, 0.7)));
  float shade = clamp(0.5 + 0.5 * lam, 0.0, 1.0);
  float edge = mix(na.w, nb.w, e);
  vBack = (n.z < -0.15 && abs(edge - 1.0) > 0.5) ? 1.0 : 0.0;
  float sh = pow(shade, 1.4);
  float rf = edge > 1.5 ? mix(0.08, 0.28, sh) : (edge > 0.5 ? 0.47 : mix(0.1, 0.4, sh));
  if (vBack > 0.5) rf = 0.1;
  vRad = uCell * rf;
  vPS = vRad * 2.0 + 2.0;
  gl_PointSize = vPS;
}
`;

const FRAG = /* glsl */ `
uniform vec3 uInk;
uniform vec3 uRed;
varying float vRed;
varying float vBack;
varying float vRad;
varying float vPS;
void main() {
  float d = length(gl_PointCoord - 0.5) * vPS;
  float a = 1.0 - smoothstep(vRad - 0.6, vRad + 0.4, d);
  if (a < 0.02) discard;
  vec3 col = mix(uInk, uRed, vRed);
  col = mix(col, vec3(0.66), vBack * (1.0 - vRed * 0.5));
  gl_FragColor = vec4(col, a);
}
`;

export interface DotScene {
  set(a: number, b: number, mix: number, yaw: number): void;
  resize(w: number, h: number, cssCell: number): void;
  render(): void;
  dispose(): void;
}

export function createScene(canvas: HTMLCanvasElement): DotScene | null {
  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ canvas, antialias: false, alpha: true, powerPreference: "low-power" });
  } catch {
    return null;
  }
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  renderer.setPixelRatio(dpr);
  renderer.setClearColor(0x000000, 0);

  const tex = new DataTexture(buildForms(), TEX_W, TEX_H, RGBAFormat, FloatType);
  tex.minFilter = NearestFilter;
  tex.magFilter = NearestFilter;
  tex.generateMipmaps = false;
  tex.needsUpdate = true;

  const geo = new BufferGeometry();
  const pos = new Float32Array(N * 3);
  for (let i = 0; i < N; i++) {
    pos[i * 3] = i;
    pos[i * 3 + 1] = ((i * 0.7548776662) % 1);
    pos[i * 3 + 2] = ((i * 0.5698402910) % 1);
  }
  geo.setAttribute("position", new BufferAttribute(pos, 3));

  const mat = new ShaderMaterial({
    vertexShader: VERT,
    fragmentShader: FRAG,
    transparent: true,
    depthTest: true,
    depthWrite: true,
    uniforms: {
      uTex: { value: tex },
      uA: { value: 0 }, uB: { value: 0 }, uMix: { value: 0 },
      uYaw: { value: 0.3 }, uPitch: { value: 0.2 },
      uCell: { value: 10 },
      uRes: { value: [1, 1] },
      uInk: { value: [0.04, 0.04, 0.04] },
      uRed: { value: [0.831, 0.125, 0.102] },
    },
  });
  const points = new Points(geo, mat);
  points.frustumCulled = false;
  const scene = new Scene();
  scene.add(points);
  const camera = new PerspectiveCamera(30, 1, 0.1, 20);
  const u = mat.uniforms as Record<string, { value: number | number[] }>;
  const res = u.uRes!.value as number[];

  return {
    set(a, b, mix, yaw) {
      u.uA!.value = a;
      u.uB!.value = b;
      u.uMix!.value = mix;
      u.uYaw!.value = yaw;
    },
    resize(w, h, cssCell) {
      renderer.setSize(w, h, false);
      res[0] = Math.round(w * dpr);
      res[1] = Math.round(h * dpr);
      u.uCell!.value = cssCell * dpr;
      camera.aspect = w / h;
      const half = Math.max(1.28, 1.34 / camera.aspect);
      camera.position.set(0, 0, half / Math.tan((camera.fov * Math.PI) / 360));
      camera.updateProjectionMatrix();
    },
    render() {
      renderer.render(scene, camera);
    },
    dispose() {
      geo.dispose(); mat.dispose(); tex.dispose(); renderer.dispose();
    },
  };
}
