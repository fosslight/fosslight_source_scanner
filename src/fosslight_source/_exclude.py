# Copyright (c) 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0

"""Source-scanner exclusion helpers (not applied to dependency discovery)."""

import logging
import os

from fosslight_util.constant import LOGGER_NAME
from fosslight_util.exclude import is_excluded_filename

logger = logging.getLogger(LOGGER_NAME)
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


def is_small_file(file_path: str) -> bool:
    """Return whether a file is at or below the KB/SCANOSS size threshold."""
    return bool(_small_file_reason(file_path))


def _small_file_reason(file_path: str, *, normalize_crlf: bool = False) -> str:
    """Return the KB exclusion reason, optionally accounting for CRLF on Windows."""
    try:
        size = os.path.getsize(file_path)
    except OSError:
        return ""
    if size <= DEFAULT_SKIP_SMALL_FILE_SIZE:
        return "small_file"
    max_normalizable_size = 2 * DEFAULT_SKIP_SMALL_FILE_SIZE
    if not normalize_crlf or size > max_normalizable_size:
        return ""

    from ._scancode_ignore_binaries import is_binary

    try:
        if is_binary(file_path):
            return ""
        with open(file_path, "rb") as source:
            contents = source.read(max_normalizable_size + 1)
    except OSError as error:
        logger.warning("Cannot check KB line-ending size for %s: %s", file_path, type(error).__name__)
        return ""
    if len(contents) != size:
        logger.warning("Skipping KB line-ending size check: input size changed: %s", file_path)
        return ""
    crlf_count = contents.count(b"\r\n")
    if b"\x00" not in contents and contents.count(b"\r") == crlf_count:
        if size - crlf_count <= DEFAULT_SKIP_SMALL_FILE_SIZE:
            return "small_file_normalized"
    return ""
