#!/usr/bin/env python
# -*- coding: utf-8 -*-
# Copyright (c) 2020 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0

import json
import os
import multiprocessing
import warnings
import logging
from typing import Tuple

from scancode import cli
import fosslight_util.constant as constant
from fosslight_util.set_log import init_log
from fosslight_util.time import current_timestamp_utc, timestamp_for_filename
from ._parsing_scancode_file_item import parsing_file_item
from ._parsing_scancode_file_item import get_error_from_header
from fosslight_util.output_format import check_output_formats_v2
from fosslight_util.exclude import (
    EXCLUDE_DIRECTORY,
    EXCLUDE_FILE_EXTENSION,
    PACKAGE_DIRECTORY,
)

logger = logging.getLogger(constant.LOGGER_NAME)
warnings.filterwarnings("ignore", category=FutureWarning)
_PKG_NAME = "fosslight_source"
SCANCODE_OUTPUT_FILE = "scancode_raw_result.json"

_MAX_IN_MEMORY_ENV = "FOSSLIGHT_SCANCODE_MAX_IN_MEMORY"
_SCANCODE_DEFAULT_MAX_IN_MEMORY = 10000
_MEMORY_FRACTION_FOR_CODEBASE = 0.4
_BYTES_PER_RESOURCE = 4096

try:
    from click.core import UNSET as _CLICK_UNSET  # Click >= 8.3
    _HAS_CLICK_UNSET = True
except ImportError:  # pragma: no cover
    _CLICK_UNSET = None
    _HAS_CLICK_UNSET = False


def _apply_scancode_unset_workaround(kwargs: dict) -> None:
    """
    Click 8.3+ uses UNSET for optional multi-value plugin defaults. Those values
    are truthy, so plugins like --facet run with UNSET and crash (not iterable).
    Replace UNSET defaults with () or None before cli.run_scan().
    """
    try:
        for opt in cli.plugin_options:
            if opt.name in kwargs:
                continue
            default = getattr(opt, "default", None)
            unset = (_HAS_CLICK_UNSET and default is _CLICK_UNSET) or (
                getattr(default, "__class__", type(None)).__name__ == "Sentinel"
            )
            if not unset:
                continue
            if getattr(opt, "multiple", False):
                kwargs[opt.name] = ()
            elif getattr(opt, "is_flag", None):
                kwargs[opt.name] = False
            else:
                kwargs[opt.name] = None
    except Exception as ex:  # pragma: no cover
        logger.debug("scancode UNSET workaround skipped: %s", ex)


_WILDCARD_EXTENSIONS = {
    "png", "mp3", "wav", "comp", "bin", "o", "db", "tflite",
    "ttf", "exe", "dll", "jpg", "jpeg", "gif",
    "zip", "tar", "tgz", "gz",
    "bmp", "webp", "ico",
} | {ext.lower() for ext in EXCLUDE_FILE_EXTENSION}


def _normalize_custom_pattern(pattern: str, abs_path_to_scan: str) -> set:
    pat = pattern.replace('\\', '/').strip()
    if not pat:
        return set()

    patterns_to_add = {pat}

    if pat.endswith("/**"):
        base = pat[:-3].rstrip("/")
        if base:
            patterns_to_add.add(base)
    elif pat.endswith("/*"):
        base = pat[:-2].rstrip("/")
        if base:
            patterns_to_add.add(base)
            patterns_to_add.add(f"{base}/**")
    elif pat.endswith("/"):
        base = pat.rstrip("/")
        if base:
            patterns_to_add.add(base)
            patterns_to_add.add(f"{base}/**")
            patterns_to_add.add(f"{base}/*")
    else:
        full_path = os.path.join(abs_path_to_scan, pat)
        if os.path.isdir(full_path):
            patterns_to_add.add(f"{pat}/**")
            patterns_to_add.add(f"{pat}/*")

    return patterns_to_add


def _expand_custom_exclude_pattern(pattern: str, abs_path_to_scan: str) -> set:
    exclude_path_normalized = os.path.normpath(
        pattern.replace('\\', '/').strip()
    ).replace("\\", "/")
    if not exclude_path_normalized:
        return set()

    patterns = set(_normalize_custom_pattern(exclude_path_normalized, abs_path_to_scan))

    if exclude_path_normalized.endswith("/**"):
        base_dir = exclude_path_normalized[:-3].rstrip("/")
        if base_dir:
            full_exclude_path = os.path.join(abs_path_to_scan, base_dir)
            if os.path.isdir(full_exclude_path):
                patterns.add(base_dir)
            patterns.add(exclude_path_normalized)
        else:
            patterns.add(exclude_path_normalized)
        return patterns

    has_glob_chars = any(char in exclude_path_normalized for char in ['*', '?', '['])
    if has_glob_chars:
        patterns.add(exclude_path_normalized)
        return patterns

    full_exclude_path = os.path.join(abs_path_to_scan, exclude_path_normalized)
    if os.path.isdir(full_exclude_path):
        base_path = exclude_path_normalized.rstrip("/")
        if base_path:
            patterns.add(base_path)
            patterns.add(f"{base_path}/**")
        else:
            patterns.add(exclude_path_normalized)
    elif os.path.isfile(full_exclude_path):
        ext = os.path.splitext(exclude_path_normalized)[1].lstrip('.').lower()
        if ext in _WILDCARD_EXTENSIONS:
            patterns.add(f"*.{ext}")
        else:
            patterns.add(f"**/{exclude_path_normalized}")
    else:
        ext = os.path.splitext(exclude_path_normalized)[1].lstrip('.').lower()
        if ext in _WILDCARD_EXTENSIONS:
            patterns.add(f"*.{ext}")
        else:
            patterns.add(exclude_path_normalized)

    return patterns


def _directory_ignore_pattern(dir_name: str) -> str:
    """Path-based glob for a directory name (avoids matching the scan root itself)."""
    normalized = dir_name.strip().strip("/").replace("\\", "/")
    if not normalized:
        return dir_name
    return f"**/{normalized}/**"


def _default_scancode_ignore_patterns(
    path_to_exclude: list = None,
    abs_path_to_scan: str = ""
) -> tuple:
    """
    Coarse ignore patterns aligned with fosslight_util.get_excluded_paths() rules.
    Directory names use path-based globs (e.g. **/tests/**) so they do not match
    the scan root directory name itself.
    Binary files are excluded separately via scancode --ignore-binaries.
    EXCLUDE_FILENAME_SOURCE is not passed to ScanCode --ignore: matching many exact
    names on a large tree is slow. Those files are dropped after parsing.
    """
    patterns = {".*"}
    for name in PACKAGE_DIRECTORY + EXCLUDE_DIRECTORY:
        patterns.add(_directory_ignore_pattern(name))
    for ext in EXCLUDE_FILE_EXTENSION:
        patterns.add(f"*.{ext}")

    for pattern in path_to_exclude or []:
        if os.path.isabs(pattern):
            pattern = os.path.relpath(pattern, abs_path_to_scan)
        patterns.update(_expand_custom_exclude_pattern(pattern, abs_path_to_scan))

    return tuple(sorted(patterns))


def _available_memory_bytes() -> int:
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return 0


def _resolve_max_in_memory() -> int:
    """
    Past --max-in-memory resources, ScanCode caches every Resource in its own
    file under the temp dir, which makes the inventory and every codebase walk
    disk bound. Raise the threshold to whatever memory allows and let ScanCode
    keep spilling beyond that.
    """
    override = os.environ.get(_MAX_IN_MEMORY_ENV, "").strip()
    if override:
        try:
            return int(override)
        except ValueError:
            logger.warning(f"Ignoring invalid {_MAX_IN_MEMORY_ENV}={override}")

    budget = _available_memory_bytes() * _MEMORY_FRACTION_FOR_CODEBASE
    resolved = int(budget // _BYTES_PER_RESOURCE)
    return max(resolved, _SCANCODE_DEFAULT_MAX_IN_MEMORY)


def _has_complete_raw_json(path: str, scan_ok: bool, results: dict) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False
    # ScanCode reports both per-file errors and output plugin errors via scan_ok.
    # Only reparse the potentially large output when the status is ambiguous.
    if scan_ok:
        return True
    try:
        with open(path, encoding="utf-8") as raw:
            data = json.load(raw)
    except (OSError, ValueError):
        return False
    files = data.get("files") if isinstance(data, dict) else None
    expected_files = (results or {}).get("files")
    return isinstance(files, list) and isinstance(expected_files, list) and len(files) == len(expected_files)


def run_scan(
    path_to_scan: str, output_file_name: str = "",
    _write_json_file: bool = False, num_cores: int = -1,
    return_results: bool = False, need_license: bool = False,
    formats: list = [], called_by_cli: bool = False,
    time_out: int = 120, correct_mode: bool = True,
    correct_filepath: str = "", path_to_exclude: list = [],
    excluded_files: list = [], hide_progress: bool = False,
    ui_mode: bool = False, raw_output_dir: str = ""
) -> Tuple[bool, str, list, list]:
    if not called_by_cli:
        global logger

    success = True
    msg = ""
    _result_log = {}
    result_list = []
    license_list = []
    _json_ext = ".json"
    _start_time = current_timestamp_utc()
    _file_time = timestamp_for_filename(_start_time)

    if not correct_filepath:
        correct_filepath = path_to_scan
    success, msg, output_path, output_files, output_extensions, formats = check_output_formats_v2(output_file_name, formats)
    if success:
        if output_path == "":  # if json output with _write_json_file not used, output_path won't be needed.
            output_path = os.getcwd()
        else:
            output_path = os.path.abspath(output_path)
        if not called_by_cli:
            while len(output_files) < len(output_extensions):
                output_files.append(None)
            for i, output_extension in enumerate(output_extensions):
                if output_files[i] is None or output_files[i] == "":
                    if output_extension == _json_ext:
                        output_files[i] = f"fosslight_opossum_src_{_file_time}"
                    else:
                        output_files[i] = f"fosslight_report_src_{_file_time}"

        if _write_json_file:
            output_json_file = os.path.join(raw_output_dir or output_path, SCANCODE_OUTPUT_FILE)
        else:
            output_json_file = ""

        if not called_by_cli:
            log_file_path = os.path.join(
                output_path, f"fosslight_log_src_{_file_time}.txt"
            )
            logger, _result_log = init_log(
                log_file_path, True, logging.INFO, logging.DEBUG,
                _PKG_NAME, path_to_scan, path_to_exclude
            )

            logger.info(f"Tool Info : {_result_log['Tool Info']}")

        num_cores = multiprocessing.cpu_count() - 1 if num_cores < 0 else num_cores

        if os.path.isdir(path_to_scan):
            try:
                time_out = float(time_out)
                pretty_params = {}
                pretty_params["path_to_scan"] = path_to_scan
                pretty_params["path_to_exclude"] = path_to_exclude
                pretty_params["output_file"] = output_file_name
                abs_path_to_scan = os.path.abspath(path_to_scan)
                ignore_tuple = _default_scancode_ignore_patterns(
                    path_to_exclude, abs_path_to_scan
                )
                logger.debug(f"Scancode ignore patterns: {len(ignore_tuple)}")
                max_in_memory = _resolve_max_in_memory()
                logger.debug(f"Scancode max_in_memory: {max_in_memory}")

                kwargs = {
                    "max_depth": 100,
                    "max_in_memory": max_in_memory,
                    "strip_root": True,
                    "license": True,
                    "copyright": True,
                    "return_results": True,
                    "processes": num_cores,
                    "pretty_params": pretty_params,
                    "output_json_pp": output_json_file,
                    # Non-UI: only files with findings (license/copyright). UI: all files.
                    "only_findings": not ui_mode,
                    "license_text": True,
                    "url": True,
                    "timeout": time_out,
                    "include": (),
                    "ignore": ignore_tuple,
                    "ignore_binaries": True,
                    "quiet": hide_progress
                }
                _apply_scancode_unset_workaround(kwargs)
                scan_ok, results = cli.run_scan(path_to_scan, **kwargs)
                if not scan_ok:
                    msg = "Source code analysis failed."
                    success = False
                if results:
                    has_error = False
                    if "headers" in results:
                        has_error, error_msg = get_error_from_header(results["headers"])
                        if has_error:
                            _result_log["Error_files"] = error_msg
                            msg = "Failed to analyze :" + error_msg
                    if "files" in results:
                        rc, result_list, parsing_msg, license_list = parsing_file_item(
                            results["files"], has_error, need_license, ui_mode=ui_mode
                        )
                        if parsing_msg:
                            _result_log["Parsing Log"] = parsing_msg
                        if rc:
                            if not success:
                                success = True
                            result_list = sorted(
                                result_list, key=lambda row: (''.join(row.licenses)))
                if output_json_file and not _has_complete_raw_json(output_json_file, scan_ok, results):
                    success = False
                    msg = f"Failed to write ScanCode raw JSON: {output_json_file}"
            except Exception as ex:
                success = False
                msg = str(ex)
                logger.error(f"Analyze {path_to_scan}: {msg}")
        else:
            success = False
            msg = f"(-p option) Check the path to scan: {path_to_scan}"

        if not return_results:
            result_list = []

    scan_result_msg = str(success) if msg == "" else f"{success}, {msg}"
    _result_log["Scan Result"] = scan_result_msg
    _result_log["Output Directory"] = output_path

    if not success:
        logger.error(f"Failed to run: {scan_result_msg}")
    return success, _result_log["Scan Result"], result_list, license_list
