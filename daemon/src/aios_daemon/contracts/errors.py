"""Alan istisnaları: core/hub/registry fırlatır, api/errors.py yalnız bunları HTTP'ye eşler.

Geriye uyum için bulunamadı istisnaları `KeyError`, karar retleri `ValueError` alt sınıfıdır;
ancak API eşlemesi yalnız bu sınıflar içindir: çıplak `KeyError`/`ValueError` 500 olur.
"""


class NotFoundError(KeyError):
    """Bilinmeyen kimlik (→ 404 not_found)."""

    def __str__(self) -> str:  # KeyError str()'i tırnaklı anahtar verir
        return f"bulunamadı: {self.args[0]}" if self.args else "bulunamadı"


class RunNotFound(NotFoundError):
    pass


class ProjectNotFound(NotFoundError):
    pass


class TaskNotFound(NotFoundError):
    pass


class DecisionRejected(ValueError):
    """Kullanıcı kararı koşunun o anki durumuna uymuyor (→ 409 conflict)."""


class RunNotResumable(DecisionRejected):
    """Koşu bu süreçte yürümüyor (yeniden başlatma sonrası); yalnız iptal edilebilir (→ 409)."""


class BaseBranchNotFound(ValueError):
    """project.yaml'daki `base_branch` repoda yerel dal olarak yok (→ 422 base_branch_not_found)."""
