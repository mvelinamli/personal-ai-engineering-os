from aios_daemon.workspace.worktree import _git_path_form  # pyright: ignore[reportPrivateUsage]


def test_git_path_form_windows_normalizes() -> None:
    a = _git_path_form("C:/Users/X/.aios/wt", windows=True)
    assert a == _git_path_form("c:\\users\\x\\.aios\\WT", windows=True)
    assert _git_path_form("\\\\?\\C:\\Users\\X", windows=True) == "c:\\users\\x"
    assert _git_path_form("\\\\?\\UNC\\srv\\s", windows=True) == "\\\\?\\unc\\srv\\s"


def test_git_path_form_posix_is_verbatim() -> None:
    assert _git_path_form("/A/b", windows=False) == "/A/b"
