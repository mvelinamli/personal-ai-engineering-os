// Build'e aktarma (ADR-008 D12): prepare (hiçbir şey yazılmaz) → açık onay ekranı → confirm.
import { useState } from "react";
import type { PromotePlan, PromoteResponse, Session } from "../../api/types";
import { Card } from "../../components/InlineCards";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { errText, useApi } from "../../hooks";
import { ApiRequestError } from "../../api/client";

interface Props {
  session: Session;
  /** Promote sonrası ya da önceki koşuyu açmak için. */
  onOpenRun: (runId: string, projectId: string | null) => void;
  /** Başarılı confirm sonrası oturum yenilensin (promoted_run_id). */
  onPromoted?: () => void;
  /** Formu kapatır (akış içi kart; verilmezse "Vazgeç" düğmesi çıkmaz). */
  onClose?: () => void;
}

const SPEC_RE = /^[A-Za-z0-9._-]+\.md$/;

function yesNo(v: boolean): string {
  return v ? "evet" : "hayır";
}

export function PromoteCard({ session, onOpenRun, onPromoted, onClose }: Props) {
  const api = useApi();
  const [path, setPath] = useState("");
  const [spec, setSpec] = useState("design-spec.md");
  const [initGit, setInitGit] = useState(false);
  const [register, setRegister] = useState(false);
  const [startBuild, setStartBuild] = useState(true);
  const [force, setForce] = useState(false);
  const [plan, setPlan] = useState<PromotePlan | null>(null);
  const [result, setResult] = useState<PromoteResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirmErr, setConfirmErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [forceNeeded, setNeedForce] = useState(false);
  // Aktarılmış oturum (snapshot yenilenince de) ya da sunucu hatasından sonra zorla seçeneği gerekir.
  // Aktarımda kullanılan/kaydedilen proje (T1); eski oturumlarda yoksa oturumun kendi projesi.
  const promotedProject = session.promoted_project_id ?? session.project_id ?? null;
  const needForce = forceNeeded || session.promoted_run_id != null;

  const specOk = SPEC_RE.test(spec) && !spec.startsWith(".") && !spec.includes("..");
  // Sunucu `~` ile başlayan yolu `invalid_path` ile reddeder: yalnız mutlak yol (`/…`).
  const canPrepare = path.trim().startsWith("/");
  const tildePath = path.trim().startsWith("~");

  const prepare = async () => {
    setBusy(true);
    setErr(null);
    try {
      setPlan(
        await api.promotePrepare(session.session_id, {
          target_project_path: path.trim(),
          spec_filename: spec,
          init_git_if_missing: initGit,
          register_project: register,
        }),
      );
    } catch (e) {
      setErr(errText(e));
      if (e instanceof ApiRequestError && (e.code === "already_promoted" || e.code === "spec_exists")) {
        setNeedForce(true);
      }
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!plan) return;
    setBusy(true);
    setConfirmErr(null);
    try {
      const r = await api.promoteConfirm(session.session_id, {
        plan_id: plan.plan_id,
        start_build: startBuild,
        force,
      });
      setResult(r);
      setPlan(null);
      onPromoted?.();
    } catch (e) {
      setConfirmErr(errText(e));
      // Plan tek kullanımlık: sunucu hata sonrası tüketmiş olabilir; yeniden hazırlama gerekir.
      if (e instanceof ApiRequestError) {
        if (e.code === "already_promoted" || e.code === "spec_exists") setNeedForce(true);
        if (e.code !== "network") setPlan(null);
        if (e.code !== "network") setErr(errText(e));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card label="Build'e aktar" testId="promote-card">
      <h3 className="text-sm font-medium text-ink">Build'e aktar</h3>
      {session.promoted_run_id && !result && (
        <p className="text-sm text-ink-2" data-testid="already-promoted">
          Bu oturum daha önce Build'e aktarıldı.{" "}
          <button
            type="button"
            className="text-ink underline"
            onClick={() => onOpenRun(session.promoted_run_id!, promotedProject)}
          >
            Koşuyu aç
          </button>
          {!promotedProject && (
            <span className="mt-1 block text-xs text-ink-3" data-testid="promoted-project-unknown">
              Proje bilinmiyor: koşu ayrıntıları açılır ama proje seçili olmadığından sol koşu listesinde
              görünmeyebilir; listeden görmek için projeyi elle seçin.
            </span>
          )}
        </p>
      )}
      {result ? (
        <div className="space-y-2 text-sm" data-testid="promote-result">
          <p className="text-signal-green">Aktarıldı.</p>
          <p className="break-all text-ink-2">Spec: {result.spec_path}</p>
          {result.created_repo && <p className="text-ink-3">Yeni git deposu oluşturuldu.</p>}
          {result.spec_truncated && (
            <p className="text-signal-amber">Spec isteğe sığmadığı için kırpılarak gömüldü; tam metin dosyada.</p>
          )}
          {result.run_id ? (
            <Button tone="primary" onClick={() => onOpenRun(result.run_id!, result.project_id)}>
              Koşuyu aç ({result.run_id})
            </Button>
          ) : (
            <div className="flex items-center gap-2">
              <p className="text-ink-3">Build başlatılmadı; proje kaydı hazır.</p>
              {onClose && <Button onClick={onClose}>Kapat</Button>}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          <label className="block text-xs text-ink-3">
            Hedef proje dizini (mutlak yol)
            <input
              className={`${inputCls} mt-1`}
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="/Users/siz/projeler/yeni-proje"
            />
            {path.trim() !== "" && !canPrepare && (
              <span className="mt-1 block text-signal-red" data-testid="path-hint">
                {tildePath ? "'~' desteklenmez; " : ""}Mutlak yol girin (örn. /Users/siz/projeler/yeni-proje).
              </span>
            )}
          </label>
          <label className="block text-xs text-ink-3">
            Spec dosya adı (.aios/specs/ altına)
            <input className={`${inputCls} mt-1`} value={spec} onChange={(e) => setSpec(e.target.value)} />
          </label>
          {!specOk && <p className="text-xs text-signal-red">Yalnızca harf, rakam, . _ - ve .md uzantısı.</p>}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={initGit} onChange={(e) => setInitGit(e.target.checked)} />
            Git deposu yoksa başlat (git init + ilk commit)
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={register} onChange={(e) => setRegister(e.target.checked)} />
            Dizini proje olarak kaydet
          </label>
          <ErrorNote text={err} />
          <div className="flex items-center gap-2">
            <Button tone="primary" disabled={busy || !canPrepare || !specOk} onClick={() => void prepare()}>
              Planı hazırla
            </Button>
            {onClose && (
              <Button onClick={onClose} disabled={busy}>
                Vazgeç
              </Button>
            )}
          </div>
          <p className="text-xs text-ink-3">Bu adım hiçbir şey yazmaz; önce özeti göreceksiniz.</p>
        </div>
      )}
      {plan && (
        <ConfirmDialog
          title="Build'e aktarmayı onayla"
          confirmLabel="Onayla ve uygula"
          tone="success"
          busy={busy}
          error={confirmErr}
          onConfirm={confirm}
          onCancel={() => {
            setPlan(null);
            setConfirmErr(null);
          }}
        >
          <PlanDetails plan={plan} />
          <label className="mt-3 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={startBuild} onChange={(e) => setStartBuild(e.target.checked)} />
            Build koşusunu hemen başlat
          </label>
          {needForce && (
            <label className="mt-1 flex items-center gap-2 text-sm">
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
              Yeniden aktar (önceki aktarma/spec dosyası üzerine)
            </label>
          )}
        </ConfirmDialog>
      )}
    </Card>
  );
}

export function PlanDetails({ plan }: { plan: PromotePlan }) {
  return (
    <div className="space-y-2 text-sm" data-testid="promote-plan">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-ink-3">Hedef</dt>
        <dd className="break-all">{plan.target_path}</dd>
        <dt className="text-ink-3">Spec dosyası</dt>
        <dd className="break-all">{plan.spec_path}</dd>
        <dt className="text-ink-3">git init</dt>
        <dd>{yesNo(plan.will_init_git)}</dd>
        <dt className="text-ink-3">Proje kaydı</dt>
        <dd>{yesNo(plan.will_register_project)}</dd>
        <dt className="text-ink-3">project.yaml</dt>
        <dd>{yesNo(plan.will_write_project_yaml)}</dd>
        <dt className="text-ink-3">Boyut</dt>
        <dd>
          spec {plan.spec_chars} · istek {plan.request_chars} karakter
        </dd>
      </dl>
      {plan.spec_truncated && (
        <p role="alert" className="rounded border border-signal-amber/40 bg-signal-amber/10 p-2 text-signal-amber" data-testid="spec-truncated">
          Spec isteğe sığmıyor: BUILD isteğine kırpılarak gömülür. Tam metin yalnız spec dosyasında olur
          (dosya worktree'de yoktur).
        </p>
      )}
      {plan.will_write_project_yaml && (
        <p className="text-signal-amber" data-testid="no-gates">
          Kapı yok: koşu doğrulaması yalnız denetçiye dayanır.
        </p>
      )}
      {!plan.will_init_git && (
        <p className="text-ink-3">
          Mevcut depoya dosya yazılır; commit atılmaz, izlenen dosyalara dokunulmaz.
        </p>
      )}
      {plan.warnings.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-signal-amber">
          {plan.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {plan.summary_markdown && (
        <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-canvas p-2 text-xs text-ink-3">
          {plan.summary_markdown}
        </pre>
      )}
    </div>
  );
}
