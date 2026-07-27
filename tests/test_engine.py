import sys
from pathlib import Path

from simreplay.engine import resolve_executable, run_process


def test_resolve_executable_preserves_selected_shim_path(tmp_path: Path, monkeypatch) -> None:
    executable = tmp_path / 'executable'
    executable.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
    executable.chmod(0o755)
    shim_directory = tmp_path / 'shims'
    shim_directory.mkdir()
    shim = shim_directory / 'example'
    shim.symlink_to(executable)
    monkeypatch.setenv('PATH', str(shim_directory))

    assert resolve_executable('example') == shim


def test_bounded_process_runner_does_not_use_shell(tmp_path: Path) -> None:
    result = run_process(
        [sys.executable, '-c', 'import sys; print("ok"); print("err", file=sys.stderr)'],
        cwd=tmp_path,
        timeout_seconds=5,
    )
    assert result.exit_code == 0
    assert result.stdout == b'ok\n'
    assert result.stderr == b'err\n'
    assert not result.timed_out
    assert not result.output_overflow


def test_bounded_process_runner_reports_timeout(tmp_path: Path) -> None:
    result = run_process(
        [sys.executable, '-c', 'import time; time.sleep(2)'],
        cwd=tmp_path,
        timeout_seconds=0.01,
    )
    assert result.exit_code is None
    assert result.timed_out
    assert not result.output_overflow


def test_bounded_process_runner_terminates_on_output_overflow(tmp_path: Path) -> None:
    result = run_process(
        [sys.executable, '-c', 'import sys; sys.stdout.buffer.write(b"x" * 100_000)'],
        cwd=tmp_path,
        timeout_seconds=5,
        maximum_output_bytes=1024,
    )
    assert result.output_overflow
    assert not result.timed_out
    assert len(result.stdout) == 1024
