"""Engine adapter protocol and bounded subprocess execution."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

from simreplay.schema import EngineAvailability, EngineDescriptor, EngineExecution, EngineRunRequest


class EngineAdapter(Protocol):
    def descriptor(self) -> EngineDescriptor: ...

    def availability(self) -> EngineAvailability: ...

    def run(self, request: EngineRunRequest, workspace: Path) -> EngineExecution: ...


@dataclass(frozen=True)
class ProcessResult:
    argv: tuple[str, ...]
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool
    output_overflow: bool


def resolve_executable(name: str) -> Path | None:
    resolved = shutil.which(name)
    return Path(resolved).absolute() if resolved else None


def deterministic_environment(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a small deterministic environment while retaining executable discovery."""

    environment = {
        'HOME': os.environ.get('HOME', ''),
        'PATH': os.environ.get('PATH', ''),
        'LANG': 'C.UTF-8',
        'LC_ALL': 'C.UTF-8',
        'TZ': 'UTC',
        'OMP_NUM_THREADS': '1',
        'OPENBLAS_NUM_THREADS': '1',
        'MKL_NUM_THREADS': '1',
    }
    if overrides:
        environment.update(overrides)
    return environment


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout_seconds: float,
    stdin: bytes | None = None,
    environment: Mapping[str, str] | None = None,
    maximum_output_bytes: int = 16 * 1024 * 1024,
) -> ProcessResult:
    """Run a trusted adapter-created argv without a shell and enforce hard output bounds."""

    if not argv or timeout_seconds <= 0 or maximum_output_bytes <= 0:
        raise ValueError('argv and positive execution bounds are required')
    input_stream = tempfile.TemporaryFile()
    try:
        if stdin is not None:
            input_stream.write(stdin)
            input_stream.seek(0)
        process = subprocess.Popen(
            tuple(argv),
            cwd=cwd,
            stdin=input_stream if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(environment or deterministic_environment()),
            start_new_session=os.name == 'posix',
        )
    except BaseException:
        input_stream.close()
        raise

    assert process.stdout is not None
    assert process.stderr is not None
    stdout = bytearray()
    stderr = bytearray()
    overflow = threading.Event()
    readers = (
        threading.Thread(
            target=_read_bounded,
            args=(process.stdout, stdout, maximum_output_bytes, overflow),
            daemon=True,
        ),
        threading.Thread(
            target=_read_bounded,
            args=(process.stderr, stderr, maximum_output_bytes, overflow),
            daemon=True,
        ),
    )
    for reader in readers:
        reader.start()

    deadline = time.monotonic() + timeout_seconds
    timed_out = False
    while process.poll() is None:
        if overflow.is_set():
            _terminate_process(process)
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            _terminate_process(process)
            break
        time.sleep(min(0.01, remaining))

    for reader in readers:
        reader.join()
    input_stream.close()
    if overflow.is_set():
        return ProcessResult(
            argv=tuple(argv),
            exit_code=process.returncode,
            stdout=bytes(stdout),
            stderr=bytes(stderr),
            timed_out=False,
            output_overflow=True,
        )
    if timed_out:
        return ProcessResult(
            argv=tuple(argv),
            exit_code=None,
            stdout=bytes(stdout),
            stderr=bytes(stderr),
            timed_out=True,
            output_overflow=False,
        )
    return ProcessResult(
        argv=tuple(argv),
        exit_code=process.returncode,
        stdout=bytes(stdout),
        stderr=bytes(stderr),
        timed_out=False,
        output_overflow=False,
    )


def _read_bounded(
    stream: BinaryIO,
    destination: bytearray,
    maximum_output_bytes: int,
    overflow: threading.Event,
) -> None:
    while not overflow.is_set():
        chunk = stream.read(64 * 1024)
        if not chunk:
            return
        remaining = maximum_output_bytes - len(destination)
        if len(chunk) > remaining:
            destination.extend(chunk[:remaining])
            overflow.set()
            return
        destination.extend(chunk)


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        _signal_process_tree(process, signal.SIGTERM)
        process.wait(timeout=1)
    except ProcessLookupError:
        process.wait()
    except subprocess.TimeoutExpired:
        if process.poll() is None:
            _signal_process_tree(process, signal.SIGKILL)
            process.wait()


def _signal_process_tree(process: subprocess.Popen[bytes], signal_number: int) -> None:
    """Signal the isolated process group, falling back to its leader if denied."""

    if os.name != 'posix':
        process.send_signal(signal_number)
        return
    try:
        os.killpg(process.pid, signal_number)
    except PermissionError:
        # Some host sandbox policies allow signaling the direct child but deny
        # process-group signaling even though Popen created a new session.
        os.kill(process.pid, signal_number)
