// Ortak giriş kutusu (Faz 8 C1/C2): Build ve Ask/Design aynı çerçeveyi kullanır. Altta yapışık form:
// yazı alanı + sol altta 3'lü mod seçici (+ isteğe bağlı nötr ek öğe) + sağ altta gönder düğmesi.
import type { KeyboardEvent, ReactNode } from "react";
import { ModeSelector } from "./ModeSelector";
import { Button, ErrorNote, inputCls } from "./ui";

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
      className="sticky bottom-0 -mx-1 space-y-2 bg-canvas px-1 pb-1 pt-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <ErrorNote text={error} />
      {banner}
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
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-3">
          <ModeSelector />
          {leading}
        </div>
        <div className="flex items-center gap-2">
          {trailing}
          <Button tone="primary" type="submit" disabled={!canSubmit}>
            {submitLabel}
          </Button>
        </div>
      </div>
    </form>
  );
}
