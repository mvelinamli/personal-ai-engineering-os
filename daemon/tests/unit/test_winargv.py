import random
import subprocess

import pytest

from aios_daemon.osutil.winargv import split_windows_cmdline as parse


@pytest.mark.parametrize(
    ("cmd", "want"),
    [
        ('x --a="b c"', ["x", "--a=b c"]),
        ('x a"b c"d', ["x", "ab cd"]),
        ('x "a" "b"c', ["x", "a", "bc"]),
        ('x "a \\"b\\" c"', ["x", 'a "b" c']),
        (r"C:\py\python.exe -c print", [r"C:\py\python.exe", "-c", "print"]),
        ('"C:\\Program Files\\py.exe" a', ["C:\\Program Files\\py.exe", "a"]),
        (r'x "a\\" b', ["x", "a\\", "b"]),
        (r"x a\\\"b", ["x", 'a\\"b']),
        (r"x a\b\\c", ["x", r"a\b\\c"]),
        ('x ""', ["x", ""]),
        ('x "a""b"', ["x", 'a"b']),
        ("x 'a b'", ["x", "'a", "b'"]),
        ("  x \t y  ", ["x", "y"]),
        ("", []),
    ],
)
def test_explicit_cases(cmd: str, want: list[str]) -> None:
    assert parse(cmd) == want


def test_list2cmdline_roundtrip_seeded() -> None:
    rng = random.Random(1234)
    alphabet = ["a", "b", " ", "\t", '"', "\\", "\\", "'", "=", "é"]
    for _ in range(3000):
        argv = ["prog"] + [
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 8)))
            for _ in range(rng.randint(0, 5))
        ]
        assert parse(subprocess.list2cmdline(argv)) == argv, argv


@pytest.mark.parametrize("windows", [True, False])
def test_join_command_roundtrips_with_gate_parser(windows: bool) -> None:
    from aios_daemon.core.gate_runner import _argv  # pyright: ignore[reportPrivateUsage]
    from aios_daemon.osutil.winargv import join_command

    args = ["C:\\Program Files\\py\\python.exe", "-c", "print('a \"b\"')\nx = 1", "plain"]
    assert _argv(join_command(args, windows=windows), windows=windows) == args
