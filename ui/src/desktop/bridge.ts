// Tauri kabuğu köprüsü (ADR-003). Rust'ta iş mantığı yok: burada yalnız komut/olay sarmalayıcıları
// ve tipler var. Tarayıcıda (Tauri dışında) `isTauri()` false döner; çağıranlar buna göre davranır.
import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export type DaemonState = "starting" | "ready" | "external" | "failed" | "stopped";

/** Rust `daemon_boot::DaemonStatus` ile birebir. */
export interface DaemonStatus {
  state: DaemonState;
  base_url: string;
  message: string | null;
}

export const EVENT_DAEMON_STATUS = "aios://daemon-status";
export const EVENT_QUIT_REQUESTED = "aios://quit-requested";

/** Tauri webview'ında mı çalışıyoruz? (Tauri v2 `__TAURI_INTERNALS__` enjekte eder.) */
export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export function daemonStatus(): Promise<DaemonStatus> {
  return invoke<DaemonStatus>("daemon_status");
}

/** Yalnız health yanıt verdiyse token döner; önbelleğe almayın (daemon her açılışta yeniler). */
export function daemonToken(): Promise<string> {
  return invoke<string>("daemon_token");
}

/** Yalnız uygulamanın başlattığı ya da düşmüş daemon için; external iken hata döner. */
export function restartDaemon(): Promise<void> {
  return invoke<void>("restart_daemon");
}

/**
 * `aios://quit-requested` alındı bildirimi. Olay gelir gelmez, olaydaki `id` ile çağrılmalı: Rust
 * 10 sn içinde o kimlikle ack görmezse webview'ı ölü sayıp onaysız çıkar; ack gelen istek asla
 * kendiliğinden çıkmaz. Eski bir isteğin kimliğiyle gelen ack Rust'ta yok sayılır.
 */
export function ackQuitRequest(id: number): Promise<void> {
  return invoke<void>("ack_quit_request", { id });
}

/** Onaylı çıkış: uygulamanın başlattığı daemon durdurulur (yarım koşular INTERRUPTED olur). */
export function confirmQuit(): Promise<void> {
  return invoke<void>("confirm_quit");
}

export function onDaemonStatus(cb: (s: DaemonStatus) => void): Promise<UnlistenFn> {
  return listen<DaemonStatus>(EVENT_DAEMON_STATUS, (e) => cb(e.payload));
}

/** `aios://quit-requested` yükü `{ id: number }`; yük yoksa ya da id sayı değilse id=0 (geri uyum). */
export function quitRequestId(payload: unknown): number {
  if (typeof payload === "object" && payload !== null) {
    const id = (payload as { id?: unknown }).id;
    if (typeof id === "number" && Number.isFinite(id)) return id;
  }
  return 0;
}

export function onQuitRequested(cb: (id: number) => void): Promise<UnlistenFn> {
  return listen<unknown>(EVENT_QUIT_REQUESTED, (e) => cb(quitRequestId(e.payload)));
}
