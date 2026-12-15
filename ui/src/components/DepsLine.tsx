import { useT } from "../i18n";
import type { TaskDeps } from "../lib/dag";

/** Asıl bağımlılıklar ve otomatik sıralama kenarları; ikisi görsel olarak ayrılır. */
export function DepsLine({ deps, testId }: { deps: TaskDeps | undefined; testId: string }) {
  const t = useT();
  if (!deps || (deps.explicit.length === 0 && deps.auto.length === 0)) return null;
  return (
    <p className="break-all text-xs text-ink-3" data-testid={testId}>
      {deps.explicit.length > 0 && <span>{t("build.deps.depends", { list: deps.explicit.join(", ") })}</span>}
      {deps.explicit.length > 0 && deps.auto.length > 0 && " · "}
      {deps.auto.length > 0 && (
        <span className="text-ink-2" title={t("build.deps.autoTitle")}>
          {t("build.deps.auto", { list: deps.auto.map((e) => e.from_task).join(", ") })}
        </span>
      )}
    </p>
  );
}
