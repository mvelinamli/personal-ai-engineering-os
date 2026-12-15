// Ajan paneli giriş kutusu (Faz 8; ADR-010 P3): Ask/Design/Build aynı çerçeveyi kullanır. Altta yapışık form:
// bağlam önerisi çipi + yazı alanı + mod seçici (+ nötr ek öğe) + gönder düğmesi. 320–640px panele sığar
// (öğeler sarılır, uzun metin taşmaz).
import type { KeyboardEvent, ReactNode } from "react";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { ContextChip } from "./ContextChip";
import { ModeSelector } from "./ModeSelector";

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
  /** Mod seçicinin yanında nötr ek öğe (ör. model etiketi). */
  leading?: ReactNode;
  /** Gönder düğmesinin solunda ek öğe (ör. iptal). */
  trailing?: ReactNode;
}) {
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
      e.preventDefault();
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
        className={`${inputCls} min-h-16`}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKey}
        aria-label={ariaLabel}
        maxLength={maxLength}
        disabled={disabled}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <ModeSelector />
          {leading}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {trailing}
          <Button tone="primary" type="submit" disabled={!canSubmit}>
            {submitLabel}
          </Button>
        </div>
      </div>
    </form>
  );
}
