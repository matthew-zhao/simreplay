"""Controller-held secret roots for non-public ModelBench simulator banks."""

from __future__ import annotations

import enum
import os
import stat
from pathlib import Path

MODELBENCH_SUITE_SECRET_ROOT_BYTES = 32


class ModelBenchSuiteBankMode(str, enum.Enum):
    """Whether exact simulator draws are reproducible from public repository state."""

    TRANSPARENT = 'transparent'
    CONTROLLER_PRIVATE = 'controller-private'


def read_owner_only_modelbench_suite_root(path: Path, *, label: str = 'ModelBench suite') -> bytes:
    """Read one exact, owner-only root without following any path symlink.

    The caller owns lifecycle and separation of the returned bytes.  This
    function deliberately returns no digest: the generated suite manifest
    already commits to the derived episode banks without persisting the root.
    """

    absolute = path.expanduser().absolute()
    parent_fd = _open_absolute_directory_no_follow(absolute.parent)
    file_fd: int | None = None
    try:
        file_fd = os.open(
            absolute.name,
            os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0),
            dir_fd=parent_fd,
        )
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'{label} secret-root path must be a regular file')
        if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
            raise ValueError(f'{label} secret-root file must be owned by the current user')
        if stat.S_IMODE(metadata.st_mode) & 0o077:
            raise ValueError(f'{label} secret-root file cannot be accessible by group or other users')
        payload = _read_exactly(file_fd, MODELBENCH_SUITE_SECRET_ROOT_BYTES + 1)
    finally:
        if file_fd is not None:
            os.close(file_fd)
        os.close(parent_fd)
    if len(payload) != MODELBENCH_SUITE_SECRET_ROOT_BYTES:
        raise ValueError(f'{label} secret-root file must contain exactly 32 raw bytes')
    return payload


def require_distinct_modelbench_roots(
    roots: tuple[tuple[str, bytes | None], ...],
) -> None:
    """Reject reuse across any supplied controller-held bank roles."""

    present = tuple((label, root) for label, root in roots if root is not None)
    for index, (left_label, left_root) in enumerate(present):
        for right_label, right_root in present[index + 1 :]:
            if left_root == right_root:
                raise ValueError(
                    f'{left_label} and {right_label} secret roots must be independent '
                    '(all supplied roles are checked pairwise)'
                )


def require_path_outside(path: Path, protected_roots: tuple[tuple[str, Path], ...]) -> None:
    """Reject a secret-root path inside any model-visible or controller output tree."""

    absolute = path.expanduser().absolute()
    resolved = absolute.resolve(strict=True)
    for label, protected in protected_roots:
        protected_absolute = protected.expanduser().absolute()
        protected_resolved = protected_absolute.resolve(strict=False)
        if (
            absolute == protected_absolute
            or protected_absolute in absolute.parents
            or resolved == protected_resolved
            or protected_resolved in resolved.parents
        ):
            raise ValueError(f'ModelBench suite secret-root file must be outside the {label}')


def _open_absolute_directory_no_follow(path: Path) -> int:
    absolute = path.absolute()
    descriptor = os.open(
        '/',
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0),
    )
    try:
        for component in absolute.parts[1:]:
            child = os.open(
                component,
                os.O_RDONLY
                | getattr(os, 'O_DIRECTORY', 0)
                | getattr(os, 'O_NOFOLLOW', 0)
                | getattr(os, 'O_CLOEXEC', 0),
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _read_exactly(file_fd: int, maximum_bytes: int) -> bytes:
    chunks: list[bytes] = []
    remaining = maximum_bytes
    while remaining:
        chunk = os.read(file_fd, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)
