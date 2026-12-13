import { useState } from "react";
import { Button, inputCls } from "./ui";

/** Token yoksa (ya da 401 alındıysa) kullanıcıdan daemon'un token dosyasının içeriğini ister
 *  (yol yapılandırılabilir; tokensız /api/health bilgi sızdırmasın diye yolu vermez).
 *  Değer sessionStorage'a yazılır (App). Yalnız tarayıcıda: Tauri kabuğunda token `daemon_token`
 *  ile otomatik alınır ve bu ekran hiç gösterilmez (App, ADR-003). */
export function TokenGate({ onSubmit, reason }: { onSubmit: (t: string) => void; reason?: string }) {
  const [value, setValue] = useState("");
  return (
    <div className="mx-auto mt-24 max-w-md space-y-3 rounded-lg border border-zinc-800 bg-zinc-900 p-6">
      <h1 className="text-lg font-semibold">Daemon bağlantısı</h1>
      <p className="text-sm text-zinc-400">
        Oturum token'ını yapıştır: daemon'un token dosyasının içeriği (varsayılan{" "}
        <code className="text-zinc-300">~/.aios/daemon.token</code>; yapılandırmadaki{" "}
        <code className="text-zinc-300">token_path</code> değiştirilmiş olabilir). Token yalnız bu sekmede
        (sessionStorage) tutulur.
      </p>
      {reason && <p className="text-sm text-amber-400">{reason}</p>}
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (value.trim()) onSubmit(value.trim());
        }}
      >
        <input
          aria-label="Token"
          type="password"
          className={inputCls}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="token"
          autoFocus
        />
        <Button tone="primary" type="submit" disabled={!value.trim()}>
          Bağlan
        </Button>
      </form>
    </div>
  );
}
