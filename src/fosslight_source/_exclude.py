# Copyright (c) 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0

"""Source-scanner exclusion helpers (not applied to dependency discovery)."""

import os

from fosslight_util.exclude import is_excluded_filename

DEFAULT_SKIP_SMALL_FILE_SIZE = 150

# Build/package config noise for license scans.
EXCLUDE_FILENAME_SOURCE = frozenset({
    "changelog", "config.guess", "config.sub", "changes", "ltmain.sh",
    "configure", "configure.ac", "depcomp", "compile", "missing", "makefile",
    "makefile.am",
    "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
    "gradlew", "gradlew.bat",
    "vite.config.ts", "vite.config.js", "vite.config.mts", "vite.config.mjs",
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
})


def is_excluded_source_filename(file_path: str) -> bool:
    return is_excluded_filename(file_path, EXCLUDE_FILENAME_SOURCE)


def is_small_file(file_path: str, *, normalize_crlf: bool = False) -> bool:
    """Return whether a file is at or below the KB/SCANOSS size threshold."""
    try:
        size = os.path.getsize(file_path)
        if size <= DEFAULT_SKIP_SMALL_FILE_SIZE:
            return True
        if not normalize_crlf or size > 2 * DEFAULT_SKIP_SMALL_FILE_SIZE:
            return False

        from ._scancode_ignore_binaries import is_binary

        with open(file_path, "rb") as source:
            contents = source.read(size + 1)
        normalized = contents.replace(b"\r\n", b"\n")
        return (
            len(contents) == size and len(normalized) <= DEFAULT_SKIP_SMALL_FILE_SIZE
            and b"\x00" not in normalized and b"\r" not in normalized and not is_binary(file_path)
        )
    except OSError:
        return False
