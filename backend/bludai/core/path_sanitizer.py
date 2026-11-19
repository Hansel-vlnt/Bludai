"""
Path Traversal / Local File Inclusion (LFI) Sanitization Utility.

Provides safe path resolution and validation against directory traversal attacks,
null-byte injection, symlink escapes, and out-of-boundary access.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Union


class PathTraversalError(ValueError):
    """Raised when an untrusted path attempts to escape the allowed base directory."""


class InvalidPathError(ValueError):
    """Raised when an input path contains invalid characters, null bytes, or is malformed."""


def safe_join_and_resolve(
    base_dir: Union[str, Path],
    untrusted_path: Union[str, Path],
    allow_nonexistent: bool = True,
    follow_symlinks: bool = False,
) -> Path:
    """
    Safely join an untrusted path to a trusted base directory and resolve it,
    ensuring the resulting canonical path stays strictly within base_dir.
    """
    str_untrusted = str(untrusted_path)
    if "\x00" in str_untrusted or "\x00" in str(base_dir):
        raise InvalidPathError("Null byte detected in path string.")

    try:
        base_path = Path(base_dir).resolve(strict=True)
    except (FileNotFoundError, RuntimeError) as err:
        raise ValueError(f"Base directory does not exist or cannot be resolved: {base_dir}") from err

    if not base_path.is_dir():
        raise ValueError(f"Base directory is not a directory: {base_path}")

    cleaned = str_untrusted.strip()
    if cleaned in ("", "."):
        return base_path

    # Reject Windows UNC network paths explicitly (\\server\share)
    if cleaned.startswith("\\\\") or cleaned.startswith("//"):
        raise PathTraversalError(f"UNC/network path blocked: '{untrusted_path}'")

    candidate_path = base_path / cleaned

    try:
        resolved_candidate = candidate_path.resolve(strict=not allow_nonexistent)
    except FileNotFoundError:
        raise FileNotFoundError(f"Requested path does not exist: {untrusted_path}")
    except RuntimeError as err:
        raise PathTraversalError(f"Symlink loop or resolution error: {err}") from err

    # Verify strict boundary confinement (handles sibling prefix traps like base vs base-secrets)
    try:
        rel_parts = resolved_candidate.relative_to(base_path).parts
    except ValueError:
        raise PathTraversalError(
            f"Path traversal detected: '{untrusted_path}' resolves outside safe base directory '{base_path}'"
        )

    if not follow_symlinks:
        # Check every path component inside base_path on both the raw candidate and resolved path
        raw_curr = candidate_path
        while raw_curr != base_path and raw_curr != raw_curr.parent:
            if raw_curr.is_symlink():
                raise PathTraversalError(
                    f"Symbolic link detected at '{raw_curr}' while follow_symlinks is False."
                )
            raw_curr = raw_curr.parent

        walk_curr = base_path
        for part in rel_parts:
            walk_curr = walk_curr / part
            if walk_curr.is_symlink():
                raise PathTraversalError(
                    f"Symbolic link detected at '{walk_curr}' while follow_symlinks is False."
                )

    return resolved_candidate
