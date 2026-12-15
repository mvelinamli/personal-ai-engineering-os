import { useState } from "react";
import { useT, type MsgRef } from "../i18n";
import { Button, inputCls } from "./ui";

/** Token yoksa (ya da 401 alındıysa) kullanıcıdan daemon'un token dosyasının içeriğini ister
 *  (yol yapılandırılabilir; tokensız /api/health bilgi sızdırmasın diye yolu vermez).
 *  Değer sessionStorage'a yazılır (App). Yalnız tarayıcıda: Tauri kabuğunda token `daemon_token`
 *  ile otomatik alınır ve bu ekran hiç gösterilmez (App, ADR-003). */
export function TokenGate({ onSubmit, reason }: { onSubmit: (t: string) => void; reason?: MsgRef }) {
  const t = useT();
  const [value, setValue] = useState("");
  return (
    <div className="mx-auto mt-24 max-w-md space-y-3 rounded-lg border border-zinc-800 bg-zinc-900 p-6">
      <h1 className="text-lg font-semibold">{t("shell.gate.title")}</h1>
      <p className="text-sm text-zinc-400">{t("shell.token.intro", { path: "~/.aios/daemon.token" })}</p>
      {reason && <p className="text-sm text-amber-400">{t(reason.key, reason.params)}</p>}
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (value.trim()) onSubmit(value.trim());
        }}
      >
        <input
          aria-label={t("shell.token.label")}
          type="password"
          className={inputCls}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={t("shell.token.placeholder")}
          autoFocus
        />
        <Button tone="primary" type="submit" disabled={!value.trim()}>
          {t("shell.token.connect")}
        </Button>
      </form>
    </div>
  );
}
