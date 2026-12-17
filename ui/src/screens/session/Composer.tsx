// Ajan paneli giriş kutusu (Faz 8; ADR-010 P3; ADR-012 D5): altta yapışık form: bağlam önerisi çipi +
// yazı alanı + alt satır (model seçici, proje çipi) + gönder düğmesi. Mod seçici yoktur (ADR-012 R4).
// 320–640px panele sığar (öğeler sarılır, uzun metin taşmaz).
import type { KeyboardEvent, ReactNode, Ref } from "react";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { ContextChip } from "./ContextChip";

/** İkincil tek seferlik eylem (ör. "Görev olarak gönder"; mod değil). Kısayol: Shift+Cmd/Ctrl+Enter. */
export interface ComposerAltAction {
  label: string;
  /** Düğme ipucu (etkinken). */
  hint: string;
  onRun: () => void;
  disabled: boolean;
  /** Devre dışıyken görünür/okunur açıklama (ör. proje yok). */
  reason?: string | null;
}

export function Composer({
  value,
  onChange,
  onSubmit,
  placeholder,
  ariaLabel,
  submitLabel,
  canSubmit,
  disabled = false,
  maxLength,
  error,
  banner,
  leading,
  trailing,
  inputRef,
  readOnly = false,
  alt,
}: {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  placeholder: string;
  ariaLabel: string;
  submitLabel: string;
  canSubmit: boolean;
  /** Yazı alanı devre dışı (proje yok / oturum arşivde). */
  disabled?: boolean;
  maxLength?: number;
  error?: string | null;
  /** Yazı alanının üstünde (hata notundan sonra) yer alan içerik. */
  banner?: ReactNode;
  /** Alt satırın solundaki öğeler (model seçici, proje çipi). */
  leading?: ReactNode;
  /** Gönder düğmesinin solunda ek öğe (ör. iptal). */
  trailing?: ReactNode;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** Gönderim sürerken metin değiştirilemez (odak ve seçim korunur). */
  readOnly?: boolean;
  alt?: ComposerAltAction;
}) {
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (e.shiftKey && alt) {
        if (!alt.disabled) alt.onRun();
        return;
      }
      onSubmit();
    }
  };
  return (
    <form
      className="sticky bottom-0 -mx-1 min-w-0 space-y-2 bg-canvas px-1 pb-1 pt-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <ErrorNote text={error} />
      {banner}
      <ContextChip text={value} onInsert={(ins) => onChange(value.trim() ? `${value.trimEnd()} ${ins} ` : `${ins} `)} />
      <textarea
        ref={inputRef}
        className={`${inputCls} min-h-16`}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKey}
        aria-label={ariaLabel}
        maxLength={maxLength}
        disabled={disabled}
        readOnly={readOnly}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          {leading}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {trailing}
          {alt && (
            <Button
              disabled={alt.disabled}
              title={alt.disabled && alt.reason ? alt.reason : alt.hint}
              aria-keyshortcuts="Shift+Meta+Enter Shift+Control+Enter"
              onClick={alt.onRun}
              data-testid="send-as-task"
            >
              {alt.label}
              {alt.disabled && alt.reason && <span className="sr-only"> ({alt.reason})</span>}
            </Button>
          )}
          <Button tone="primary" type="submit" disabled={!canSubmit}>
            {submitLabel}
          </Button>
        </div>
      </div>
    </form>
  );
}
