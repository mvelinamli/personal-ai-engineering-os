"""Üç katmanlı yapılandırma şemaları: config.yaml, routing_policy.yaml, project.yaml."""

from typing import Literal

from pydantic import BaseModel, Field

from aios_daemon.contracts.blackboard import TaskCategory
from aios_daemon.contracts.control import VerificationPolicy

DriverName = Literal["claude_code_cli", "openai_codex_cli", "openai_compatible_http", "mock"]


# --- ~/.aios/config.yaml ------------------------------------------------------------------------


class DaemonSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 7337
    worktree_root: str = "~/.aios/worktrees"
    lab_db_path: str = "~/.aios/lab.db"


class ProviderConfig(BaseModel):
    driver: DriverName
    binary: str | None = None  # CLI sürücüleri
    base_url: str | None = None  # HTTP sürücüleri
    json_mode: Literal["json_schema", "json_object", "none"] = "json_schema"
    max_concurrency: int = Field(default=1, ge=1)
    cooldown_on_quota_sec: int = 900
    models: dict[str, str]  # takma ad → somut model kimliği


class AppConfig(BaseModel):
    version: int = 1
    daemon: DaemonSettings = Field(default_factory=DaemonSettings)
    providers: dict[str, ProviderConfig]


# --- ~/.aios/routing_policy.yaml ----------------------------------------------------------------


class ModelRef(BaseModel):
    provider: str
    model: str  # ProviderConfig.models içindeki takma ad


class Profile(BaseModel):
    primary: ModelRef | None = None
    fallback: list[ModelRef] = Field(default_factory=list[ModelRef])
    candidates: list[ModelRef] = Field(default_factory=list[ModelRef])

    def chain(self) -> list[ModelRef]:
        """Denenecek sıra: primary + fallback, ya da candidates."""
        head = [self.primary] if self.primary is not None else []
        return [*head, *self.fallback, *self.candidates]


class RoutingRules(BaseModel):
    fast_path_max_files: int = 1
    by_category: dict[TaskCategory, str]


class LabExperiments(BaseModel):
    shadow_enabled: bool = False
    shadow_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    candidates: list[ModelRef] = Field(default_factory=list[ModelRef])


class RoutingPolicy(BaseModel):
    version: int = 1
    policy_revision: str
    profiles: dict[str, Profile]
    routing_rules: RoutingRules
    verification: VerificationPolicy = Field(default_factory=VerificationPolicy)
    lab_experiments: LabExperiments = Field(default_factory=LabExperiments)


# --- <proje>/.aios/project.yaml -----------------------------------------------------------------


class GateSpec(BaseModel):
    name: Literal["build", "lint", "typecheck", "test"]
    command: str
    required: bool = True
    timeout_sec: int = 600


class ProjectConfig(BaseModel):
    project_name: str
    primary_language: str
    base_branch: str = "main"
    context_file: str = ".aios/context.md"
    protected_paths: list[str] = Field(default_factory=lambda: [".env*", ".aios/project.yaml"])
    critical_paths: list[str] = Field(default_factory=list[str])
    autofix: list[str] = Field(default_factory=list[str])
    gates: list[GateSpec] = Field(default_factory=list[GateSpec])
