// Orta alan "Karar Defteri" / "spec" sekmesi (ADR-010 P3): `kind: "spec"` sekmesi. Ajan panelindeki
// oturumun defterini HTTP ile okur (ikinci WebSocket açmaz); panel defteri değiştirince tazelenir.
import { useCallback, useEffect, useRef, useState } from "react";
import type { DecisionLedger, LedgerRevisionInfo } from "../../api/types";
import { Empty, ErrorNote } from "../../components/ui";
import { errText, useApi } from "../../hooks";
import { useT } from "../../i18n";
import type { EditorTab } from "../../layout/shellState";
import { LedgerPanel } from "./LedgerPanel";
import { emitLedgerReverted, onLedgerChanged } from "./ledgerBus";

export function SessionDocTab({ tab }: { tab: EditorTab }) {
  const api = useApi();
  const t = useT();
  const sessionId = tab.ref.sessionId ?? "";
  const [ledger, setLedger] = useState<DecisionLedger | null>(null);
  const [revisions, setRevisions] = useState<LedgerRevisionInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Yalnız en son yükleme sonucu uygulanır; bileşen sökülünce setState yapılmaz.
  const seq = useRef(0);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    if (!sessionId) return;
    const mine = ++seq.current;
    const current = () => alive.current && seq.current === mine;
    try {
      const [l, r] = await Promise.all([api.sessionLedger(sessionId), api.ledgerRevisions(sessionId)]);
      if (!current()) return;
      setLedger(l);
      setRevisions(r);
      setErr(null);
    } catch (e) {
      if (current()) setErr(errText(e));
    } finally {
      if (current()) setLoaded(true);
    }
  }, [api, sessionId]);

  useEffect(() => {
    void load();
    return onLedgerChanged((sid) => {
      if (sid === sessionId) void load();
    });
  }, [load, sessionId]);

  const revert = async (revision: number) => {
    setBusy(true);
    try {
      const l = await api.revertLedger(sessionId, revision);
      if (!alive.current) return;
      setLedger(l);
      // Ajan panelindeki defter satırı da tazelensin (ledgerBus).
      emitLedgerReverted(sessionId);
      // Revizyon listesi de bu sekmede tazelensin.
      void load();
    } catch (e) {
      if (alive.current) setErr(errText(e));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  if (!sessionId) return <Empty>{t("session.view.none")}</Empty>;
  return (
    <div className="mx-auto max-w-3xl space-y-3" data-testid="session-doc-tab">
      <ErrorNote text={err} />
      {!loaded ? (
        <Empty>{t("session.view.loading")}</Empty>
      ) : (
        <LedgerPanel
          key={tab.ref.view ?? "ledger"}
          ledger={ledger}
          revisions={revisions}
          lastChange={null}
          busy={busy}
          onRevert={(r) => void revert(r)}
          initialTab={tab.ref.view === "spec" ? "spec" : "ledger"}
        />
      )}
    </div>
  );
}
