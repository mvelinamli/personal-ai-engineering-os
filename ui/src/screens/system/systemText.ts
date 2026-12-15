// Sistem ekranları (Faz 8 C4) için metin eşlemeleri (i18n). Kararlar daemon'dadır; burada yalnız gösterim.
import { ApiRequestError } from "../../api/client";
import type { DoctorCheckItem, DoctorReport } from "../../api/types";
import { errText } from "../../hooks";
import { t } from "../../i18n";

export const overallLabel = (s: DoctorReport["overall_status"]): string => t(`system.overall.${s}`);
export const overallHelp = (s: DoctorReport["overall_status"]): string => t(`system.overallHelp.${s}`);

export const CATEGORY_ORDER: readonly DoctorCheckItem["category"][] = ["core", "config", "provider", "local_llm", "daemon"];

export const categoryLabel = (c: DoctorCheckItem["category"]): string => t(`system.category.${c}`);

export const checkStatusLabel = (c: DoctorCheckItem["status"]): string => t(`system.checkStatus.${c}`);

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
  if (e instanceof ApiRequestError && (e.status === 504 || e.code === "doctor_timeout")) return t("system.err.doctorTimeout");
  if (e instanceof ApiRequestError && e.code === "setup_failed") return setupFailedText();
  return errText(e);
}

export const restartText = (): string => t("system.restartText");

export function setupFailedText(): string {
  return t("system.err.setupFailed");
}

/** `POST /api/system/bootstrap` hataları. */
export function bootstrapErrorText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    if (e.status === 409 || e.code === "unsafe_home") return t("system.err.unsafeHome", { message: e.message });
    if (e.code === "setup_failed") return setupFailedText();
  }
  return errText(e);
}

/** `POST /api/projects/init` hataları (ADR-009 D9: 400/403/500). */
export function initErrorText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    switch (e.code) {
      case "invalid_project":
        return t("system.err.init.invalid_project");
      case "not_git_repo":
        return t("system.err.init.not_git_repo");
      case "forbidden_path":
        return t("system.err.init.forbidden_path");
      case "unsafe_target":
        return t("system.err.init.unsafe_target");
      case "init_failed":
        return t("system.err.init.init_failed");
      case "setup_required":
        return t("system.err.init.setup_required");
      case "project_exists":
        return t("system.err.init.project_exists");
    }
    if (e.status === 400) return t("system.err.init.badRequest", { message: e.message });
    if (e.status === 403) return t("system.err.init.forbidden", { message: e.message });
    if (e.status >= 500) return t("system.err.init.server", { message: e.message });
  }
  return errText(e);
}
