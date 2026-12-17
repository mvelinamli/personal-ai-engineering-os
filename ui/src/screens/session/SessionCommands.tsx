// Oturum komutları (Faz 8 C2): "Oturum aç: <ad>" (aktif) ve "Arşivden oturum aç: <ad>" komutlarını
// her görünümde Cmd+K paletine ekler. Kabuğun yenileme sayacı (`refreshSeq`) değişince liste tazelenir.
import { useCallback } from "react";
import { useRegisterCommands, type Command } from "../../commands/registry";
import type { Session } from "../../api/types";
import { useApi, useLoader } from "../../hooks";
import { useShell } from "../../layout/shellState";
import { useT } from "../../i18n";
import { SESSION_MODE_LABEL } from "../../lib/labels";

export function SessionCommands() {
  const api = useApi();
  const t = useT();
  const { state } = useShell();
  const active = useLoader(() => api.listSessions({ status: "active", limit: 100 }), [api], state.refreshSeq);
  const archived = useLoader(() => api.listSessions({ status: "archived", limit: 100 }), [api], state.refreshSeq);
  const activeList = Array.isArray(active.data) ? active.data : null;
  const archivedList = Array.isArray(archived.data) ? archived.data : null;

  useRegisterCommands(
    useCallback((): Command[] => {
      const mk = (s: Session, isArchived: boolean): Command => ({
        id: `session.open.${s.session_id}`,
        title: t(isArchived ? "session.cmd.openArchived" : "session.cmd.open", {
          title: s.title || t("session.untitled"),
        }),
        group: t("session.cmd.group"),
        keywords: [
          "oturum",
          "session",
          SESSION_MODE_LABEL[s.mode] ?? s.mode,
          ...(isArchived ? [t("session.cmd.archiveKeyword")] : []),
        ],
        // ADR-012 P1 uyum: "chat" oturumları P2'deki birleşik panele dek DESIGN görünümünde açılır.
        run: ({ dispatch }) =>
          dispatch({ type: "openSession", mode: s.mode === "chat" ? "design" : s.mode, id: s.session_id }),
      });
      return [...(activeList ?? []).map((s) => mk(s, false)), ...(archivedList ?? []).map((s) => mk(s, true))];
    }, [activeList, archivedList, t]),
  );
  return null;
}
