// Build'e aktarma (ADR-008 D12): prepare (hiçbir şey yazılmaz) → açık onay ekranı → confirm.
import { useState } from "react";
import type { PromotePlan, PromoteResponse, Session } from "../../api/types";
import { Card } from "../../components/InlineCards";
import { FolderPicker } from "../../components/FolderPicker";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { errText, useApi } from "../../hooks";
import { t, useT } from "../../i18n";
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
  return v ? t("session.promote.yes") : t("session.promote.no");
}

export function PromoteCard({ session, onOpenRun, onPromoted, onClose }: Props) {
  const api = useApi();
  const t = useT();
  const [path, setPath] = useState("");
  const [browsing, setBrowsing] = useState(false);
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
    <Card label={t("session.promote.title")} testId="promote-card">
      <h3 className="text-sm font-medium text-ink">{t("session.promote.title")}</h3>
      {session.promoted_run_id && !result && (
        <p className="text-sm text-ink-2" data-testid="already-promoted">
          {t("session.promote.already")}{" "}
          <button
            type="button"
            className="text-ink underline"
            onClick={() => onOpenRun(session.promoted_run_id!, promotedProject)}
          >
            {t("session.promote.openRun")}
          </button>
          {!promotedProject && (
            <span className="mt-1 block text-xs text-ink-3" data-testid="promoted-project-unknown">
              {t("session.promote.projectUnknown")}
            </span>
          )}
        </p>
      )}
      {result ? (
        <div className="space-y-2 text-sm" data-testid="promote-result">
          <p className="text-signal-green">{t("session.promote.done")}</p>
          <p className="break-all text-ink-2">{t("session.promote.specPath", { path: result.spec_path })}</p>
          {result.created_repo && <p className="text-ink-3">{t("session.promote.createdRepo")}</p>}
          {result.spec_truncated && (
            <p className="text-signal-amber">{t("session.promote.specTruncated")}</p>
          )}
          {result.run_id ? (
            <Button tone="primary" onClick={() => onOpenRun(result.run_id!, result.project_id)}>
              {t("session.promote.openRunId", { id: result.run_id })}
            </Button>
          ) : (
            <div className="flex items-center gap-2">
              <p className="text-ink-3">{t("session.promote.notStarted")}</p>
              {onClose && <Button onClick={onClose}>{t("session.promote.close")}</Button>}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          <label className="block text-xs text-ink-3">
            {t("session.promote.targetDir")}
            <span className="mt-1 flex gap-2">
              <input
                className={inputCls}
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder={t("session.promote.pathPlaceholder")}
              />
              <Button onClick={() => setBrowsing(true)} disabled={busy}>
                {t("folderPicker.browse")}
              </Button>
            </span>
            {path.trim() !== "" && !canPrepare && (
              <span className="mt-1 block text-signal-red" data-testid="path-hint">
                {tildePath ? t("session.promote.tildeUnsupported") : ""}
                {t("session.promote.absHint")}
              </span>
            )}
          </label>
          <label className="block text-xs text-ink-3">
            {t("session.promote.specName")}
            <input className={`${inputCls} mt-1`} value={spec} onChange={(e) => setSpec(e.target.value)} />
          </label>
          {!specOk && <p className="text-xs text-signal-red">{t("session.promote.specNameHint")}</p>}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={initGit} onChange={(e) => setInitGit(e.target.checked)} />
            {t("session.promote.initGit")}
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={register} onChange={(e) => setRegister(e.target.checked)} />
            {t("session.promote.register")}
          </label>
          <ErrorNote text={err} />
          <div className="flex items-center gap-2">
            <Button tone="primary" disabled={busy || !canPrepare || !specOk} onClick={() => void prepare()}>
              {t("session.promote.prepare")}
            </Button>
            {onClose && (
              <Button onClick={onClose} disabled={busy}>
                {t("session.promote.cancel")}
              </Button>
            )}
          </div>
          <p className="text-xs text-ink-3">{t("session.promote.prepareNote")}</p>
        </div>
      )}
      {browsing && (
        <FolderPicker
          initialPath={path.trim()}
          onCancel={() => setBrowsing(false)}
          onSelect={(f) => {
            setPath(f.path);
            setBrowsing(false);
          }}
        />
      )}
      {plan && (
        <ConfirmDialog
          title={t("session.promote.confirmTitle")}
          confirmLabel={t("session.promote.confirmLabel")}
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
            {t("session.promote.startBuild")}
          </label>
          {needForce && (
            <label className="mt-1 flex items-center gap-2 text-sm">
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
              {t("session.promote.force")}
            </label>
          )}
        </ConfirmDialog>
      )}
    </Card>
  );
}

export function PlanDetails({ plan }: { plan: PromotePlan }) {
  const t = useT();
  return (
    <div className="space-y-2 text-sm" data-testid="promote-plan">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-ink-3">{t("session.promote.planTarget")}</dt>
        <dd className="break-all">{plan.target_path}</dd>
        <dt className="text-ink-3">{t("session.promote.planSpecFile")}</dt>
        <dd className="break-all">{plan.spec_path}</dd>
        <dt className="text-ink-3">git init</dt>
        <dd>{yesNo(plan.will_init_git)}</dd>
        <dt className="text-ink-3">{t("session.promote.planRegister")}</dt>
        <dd>{yesNo(plan.will_register_project)}</dd>
        <dt className="text-ink-3">project.yaml</dt>
        <dd>{yesNo(plan.will_write_project_yaml)}</dd>
        <dt className="text-ink-3">{t("session.promote.planSize")}</dt>
        <dd>
          {t("session.promote.planSizeValue", { spec: plan.spec_chars, request: plan.request_chars })}
        </dd>
      </dl>
      {plan.spec_truncated && (
        <p role="alert" className="rounded border border-signal-amber/40 bg-signal-amber/10 p-2 text-signal-amber" data-testid="spec-truncated">
          {t("session.promote.planTruncated")}
        </p>
      )}
      {plan.will_write_project_yaml && (
        <p className="text-signal-amber" data-testid="no-gates">
          {t("session.promote.planNoGates")}
        </p>
      )}
      {!plan.will_init_git && (
        <p className="text-ink-3">
          {t("session.promote.planExistingRepo")}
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
