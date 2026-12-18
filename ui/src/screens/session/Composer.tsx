// Ajan paneli giriş kutusu (Faz 8; ADR-010 P3; ADR-012 D5; ADR-013 D5): panelin en altına sabit form (akış
// onun üstünde kayar): bağlam önerisi çipi + yazı alanı + alt satır (model seçici) + gönder düğmesi.
// Mod seçici, proje çipi ve "görev olarak gönder" eylemi yoktur.
// 320–640px panele sığar (öğeler sarılır, uzun metin taşmaz).
import type { KeyboardEvent, ReactNode, Ref } from "react";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { ContextChip } from "./ContextChip";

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
  /** Alt satırın solundaki öğeler (model seçici, gizli dosya uyarısı). */
  leading?: ReactNode;
  /** Gönder düğmesinin solunda ek öğe (ör. iptal). */
  trailing?: ReactNode;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** Gönderim sürerken metin değiştirilemez (odak ve seçim korunur). */
  readOnly?: boolean;
}) {
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
      e.preventDefault();
      onSubmit();
    }
  };
  return (
    <form
      className="min-w-0 shrink-0 space-y-2 bg-surface pt-3"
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
          <Button tone="primary" type="submit" disabled={!canSubmit}>
            {submitLabel}
          </Button>
        </div>
      </div>
    </form>
  );
}
