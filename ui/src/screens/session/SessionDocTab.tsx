// Orta alan "Karar Defteri" / "spec" sekmesi (ADR-010 P3): `kind: "spec"` sekmesi. Ajan panelindeki
// oturumun defterini HTTP ile okur (ikinci WebSocket açmaz); panel defteri değiştirince tazelenir.
import { useCallback, useEffect, useState } from "react";
import type { DecisionLedger, LedgerRevisionInfo } from "../../api/types";
import { Empty, ErrorNote } from "../../components/ui";
import { errText, useApi } from "../../hooks";
import { useT } from "../../i18n";
import type { EditorTab } from "../../layout/shellState";
import { LedgerPanel } from "./LedgerPanel";
import { onLedgerChanged } from "./ledgerBus";

export function SessionDocTab({ tab }: { tab: EditorTab }) {
  const api = useApi();
  const t = useT();
  const sessionId = tab.ref.sessionId ?? "";
  const [ledger, setLedger] = useState<DecisionLedger | null>(null);
  const [revisions, setRevisions] = useState<LedgerRevisionInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!sessionId) return;
    try {
      const [l, r] = await Promise.all([api.sessionLedger(sessionId), api.ledgerRevisions(sessionId)]);
      setLedger(l);
      setRevisions(r);
      setErr(null);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setLoaded(true);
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
      setLedger(await api.revertLedger(sessionId, revision));
      await load();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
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
