// Sistem ekranları (Faz 8 C4) için Türkçe metin eşlemeleri. Kararlar daemon'dadır; burada yalnız gösterim.
import { ApiRequestError } from "../../api/client";
import type { DoctorCheckItem, DoctorReport } from "../../api/types";
import { errText } from "../../hooks";

export const OVERALL_LABEL: Record<DoctorReport["overall_status"], string> = {
  ready: "Hazır",
  degraded: "Kısmen hazır",
  blocked: "Engelli",
};

export const OVERALL_HELP: Record<DoctorReport["overall_status"], string> = {
  ready: "Her şey yolunda; Build, Ask ve Design kullanılabilir.",
  degraded: "Çalışabilir ama bazı özellikler eksik (aşağıdaki uyarılara bakın).",
  blocked: "Devam etmeden önce aşağıdaki hataların giderilmesi gerekir.",
};

export const CATEGORY_ORDER: readonly DoctorCheckItem["category"][] = ["core", "config", "provider", "local_llm", "daemon"];

export const CATEGORY_LABEL: Record<DoctorCheckItem["category"], string> = {
  core: "Çekirdek araçlar",
  config: "Yapılandırma",
  provider: "Sağlayıcılar",
  local_llm: "Yerel model",
  daemon: "Daemon",
};

export const CHECK_STATUS_LABEL: Record<DoctorCheckItem["status"], string> = {
  pass: "Tamam",
  warn: "Uyarı",
  fail: "Hata",
};

export const CHECK_STATUS_CLS: Record<DoctorCheckItem["status"], string> = {
  pass: "text-signal-green",
  warn: "text-signal-amber",
  fail: "text-signal-red",
};

export const OVERALL_CLS: Record<DoctorReport["overall_status"], string> = {
  ready: "text-signal-green",
  degraded: "text-signal-amber",
  blocked: "text-signal-red",
};

/** Teşhis hatası: 504 zaman aşımı sakin bir dille anlatılır. */
export function doctorErrorText(e: unknown): string {
  if (e instanceof ApiRequestError && (e.status === 504 || e.code === "doctor_timeout"))
    return "Teşhis zaman aşımına uğradı (yaklaşık 20 sn). Bir sağlayıcı yanıt vermiyor olabilir; yeniden deneyin.";
  if (e instanceof ApiRequestError && e.code === "setup_failed") return setupFailedText();
  return errText(e);
}

export const RESTART_TEXT = "Yapılandırma dosyaları oluşturuldu ancak daemon'un yeniden başlatılması gerekiyor. Daemon'u yeniden başlatın, sonra bu sayfayı yenileyin.";

export function setupFailedText(): string {
  return "Kurulum tamamlanamadı: daemon kurulum modunda kaldı. Daemon günlüğüne bakın, sorunu giderip daemon'u yeniden başlatın.";
}

/** `POST /api/system/bootstrap` hataları. */
export function bootstrapErrorText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    if (e.status === 409 || e.code === "unsafe_home")
      return `~/.aios dizini güvenli değil, bu yüzden hiçbir şey yazılmadı (${e.message}). Dizini kendiniz düzeltin (sahibi siz olmalı, sembolik bağ olmamalı) ve daemon'u yeniden başlatın.`;
    if (e.code === "setup_failed") return setupFailedText();
  }
  return errText(e);
}

/** `POST /api/projects/init` hataları (ADR-009 D9: 400/403/500). */
export function initErrorText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    switch (e.code) {
      case "invalid_project":
        return "Klasör bulunamadı ya da proje olarak kullanılamıyor. Yolu kontrol edin.";
      case "not_git_repo":
        return "Bu klasör bir git deposu değil. \"Git deposu yoksa başlat\" seçeneğini işaretleyin ya da önce `git init` çalıştırın.";
      case "forbidden_path":
        return "Bu konuma izin verilmiyor (ev dizini dışında ya da korumalı bir konum).";
      case "unsafe_target":
        return "Hedef güvenli değil (sembolik bağ ya da yazılamayan dosya); hiçbir dosya yazılmadı.";
      case "init_failed":
        return "Proje başlatılamadı (sunucu hatası). Daemon günlüğüne bakın.";
      case "setup_required":
        return "Önce kurulum tamamlanmalı (Ayarlar / Sistem Sağlığı).";
      case "project_exists":
        return "Bu proje zaten kayıtlı.";
    }
    if (e.status === 400) return `Geçersiz istek: ${e.message}`;
    if (e.status === 403) return `İzin verilmedi: ${e.message}`;
    if (e.status >= 500) return `Sunucu hatası: ${e.message}`;
  }
  return errText(e);
}
