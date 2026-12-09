#!/usr/bin/env python
# -*- coding: utf-8 -*-
# Copyright (c) 2020 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0

import sys
import os
import time
import warnings
import logging
import re
import urllib.request
import urllib.error
import fosslight_util.constant as constant
from fosslight_util.set_log import init_log
from ._help import print_version, print_help_msg_source_scanner
from ._license_matched import get_license_list_to_print
from fosslight_util.output_format import check_output_formats_v2, write_output_file
from fosslight_util.write_excel import get_header_row
from fosslight_util.correct import correct_with_yaml
from fosslight_util.parsing_yaml import SUPPORT_OSS_INFO_FILES
from .run_scancode import run_scan
from fosslight_util.exclude import get_excluded_paths
from ._exclude import EXCLUDE_FILENAME_SOURCE, _small_file_reason, is_excluded_source_filename
from .run_scanoss import run_scanoss_py
from .run_scanoss import get_scanoss_extra_info
import yaml
import tqdm
import argparse
from .run_spdx_extractor import get_spdx_downloads
from .run_manifest_extractor import get_manifest_licenses_and_comment
from ._scan_item import SourceItem, resolve_kb_config, is_notice_file, is_manifest_file
from ._kb_client import (
    _fetch_origin_urls_with_misses, create_kb_ssl_context, fetch_origin_urls_via_scan_job, kb_ssl_verify_enabled,
)
from fosslight_util.cover import dump_result_log
from fosslight_util.time import current_timestamp_utc, format_running_time, timestamp_for_filename
from fosslight_util.oss_item import ScannerItem
from typing import Optional, Tuple
import shutil
from fosslight_util.merge import _add_pre_merge_sheet, merge_results_by_folder
from . import _diagnostics as diagnostics


SRC_SHEET_NAME = 'SRC_FL_Source'
PRE_MERGE_SHEET_NAME = '.SRC_FL_Source_no_merge'
KB_REFERENCE_HEADER = ['ID', 'Source Path', 'KB Origin URL', 'Evidence']
ALL_MODE = 'all'
SCANNER_TYPE = ['kb', 'scancode', 'scanoss', ALL_MODE]
OSS_INFO_CORRECTION_COMMENT = "Excluded because it's OSS info correction file"


logger = logging.getLogger(constant.LOGGER_NAME)
warnings.filterwarnings("ignore", category=FutureWarning)
PKG_NAME = "fosslight_source"
RESULT_KEY = "Scan Result"


def main() -> None:
    _result_log = {}

    path_to_scan = os.getcwd()
    path_to_exclude = []
    write_json_file = False
    output_file_name = ""
    print_matched_text = False
    formats = []
    selected_scanner = ""
    correct_mode = True

    time_out = 120
    core = -1

    parser = argparse.ArgumentParser(description='FOSSLight Source', prog='fosslight_source', add_help=False)
    parser.add_argument('-h', '--help', action='store_true', required=False)
    parser.add_argument('-v', '--version', action='store_true', required=False)
    parser.add_argument('-p', '--path', nargs=1, type=str, required=False)
    parser.add_argument('-j', '--json', action='store_true', required=False)
    parser.add_argument('-o', '--output', nargs=1, type=str, required=False, default="")
    parser.add_argument('-m', '--matched', action='store_true', required=False)
    parser.add_argument('-f', '--formats', nargs='*', type=str, required=False)
    parser.add_argument('-s', '--scanner', nargs=1, type=str, required=False, default=ALL_MODE)
    parser.add_argument('-t', '--timeout', type=int, required=False, default=120)
    parser.add_argument('-c', '--cores', type=int, required=False, default=-1)
    parser.add_argument('-e', '--exclude', nargs='*', required=False, default=[])
    parser.add_argument('--no_correction', action='store_true', required=False)
    parser.add_argument('--correct_fpath', nargs=1, type=str, required=False)
    parser.add_argument('--hide_progress', action='store_true', required=False)
    parser.add_argument('--kb_url', type=str, required=False, default="")
    parser.add_argument('--kb_token', type=str, required=False, default="")
    parser.add_argument('--no_merge', action='store_true', required=False)
    parser.add_argument('--ui', action='store_true', required=False)

    args = parser.parse_args()
    if args.help:
        print_help_msg_source_scanner()
    if args.version:
        print_version(PKG_NAME)
    if not args.path:
        path_to_scan = os.getcwd()
    else:
        path_to_scan = ''.join(args.path)
    if args.exclude:
        path_to_exclude = args.exclude
    if args.json:
        write_json_file = True
    output_file_name = ''.join(args.output)
    if args.matched:
        print_matched_text = True
    if args.formats:
        formats = list(args.formats)
    if args.scanner:
        selected_scanner = ''.join(args.scanner)
    if args.no_correction:
        correct_mode = False
    correct_filepath = path_to_scan
    if args.correct_fpath:
        correct_filepath = ''.join(args.correct_fpath)
    hide_progress = args.hide_progress
    kb_url = args.kb_url
    kb_token = args.kb_token
    merge_by_folder = not args.no_merge
    ui_mode = args.ui

    time_out = args.timeout
    core = args.cores

    if os.path.isdir(path_to_scan):
        result = run_scanners(path_to_scan, output_file_name, write_json_file, core, True,
                              print_matched_text, formats, time_out, correct_mode, correct_filepath,
                              selected_scanner, path_to_exclude, hide_progress=hide_progress,
                              kb_url=kb_url, kb_token=kb_token,
                              merge_by_folder=merge_by_folder, ui_mode=ui_mode)

        _result_log["Scan Result"] = result[1]
        try:
            logger.info(yaml.safe_dump(_result_log, allow_unicode=True, sort_keys=True))
        except Exception as ex:
            logger.debug(f"Failed to print log.: {ex}")
    else:
        logger.error(f"(-p option) Input path({path_to_scan}) is not a directory. Please enter a valid path.")
        sys.exit(1)


def create_report_file(
    _start_time: str, merged_result: list,
    license_list: list, scanoss_result: list,
    selected_scanner: str, need_license: bool = False,
    output_path: str = "", output_files: list = [],
    output_extensions: list = [], correct_mode: bool = True,
    correct_filepath: str = "", path_to_scan: str = "", path_to_exclude: list = [],
    formats: list = [], scanoss_skipped: bool = False, files_count: int = 0, final_output_path: str = "",
    run_kb_msg: str = "", merge_by_folder: bool = True
) -> 'ScannerItem':
    """
    Create report files for given scanned result.

    :param start_time: start time of scanning.
    :param scanned_result: scanned result.
    :param license_list: matched text (only for scancode).
    :param need_license: if requested, output matched text (only for scancode).
    """
    sheet_list = {}
    _json_ext = ".json"
    name_time = timestamp_for_filename(_start_time)

    output_path = os.path.abspath(output_path)

    if not output_files:
        # If -o does not contains file name, set default name
        while len(output_files) < len(output_extensions):
            output_files.append(None)
        for i, output_extension in enumerate(output_extensions):
            if output_files[i] is None or output_files[i] == "":
                if formats:
                    if formats[i].startswith('spdx'):
                        output_files[i] = f"fosslight_spdx_src_{name_time}"
                    elif formats[i].startswith('cyclonedx'):
                        output_files[i] = f'fosslight_cyclonedx_src_{name_time}'
                    else:
                        if output_extension == _json_ext:
                            output_files[i] = f"fosslight_opossum_src_{name_time}"
                        else:
                            output_files[i] = f"fosslight_report_src_{name_time}"
                else:
                    if output_extension == _json_ext:
                        output_files[i] = f"fosslight_opossum_src_{name_time}"
                    else:
                        output_files[i] = f"fosslight_report_src_{name_time}"
    if not correct_filepath:
        correct_filepath = path_to_scan

    scan_item = ScannerItem(PKG_NAME, _start_time)
    scan_item.set_cover_pathinfo(path_to_scan, path_to_exclude)
    scan_item.set_cover_comment(f"Scanned files: {files_count}")

    if merged_result:
        scan_item.set_cover_comment(f"Detected source : {len(merged_result)}")
    else:
        if files_count < 1:
            scan_item.set_cover_comment("(No file detected.)")
        else:
            scan_item.set_cover_comment("(No OSS detected.)")

    if scanoss_skipped:
        is_kb_success = run_kb_msg != "" and run_kb_msg.endswith("Completed")
        if is_kb_success:
            scan_item.set_cover_comment("SCANOSS replaced with KB")
        else:
            scan_item.set_cover_comment("SCANOSS skipped")

    if run_kb_msg and not run_kb_msg.endswith("Completed"):
        scan_item.set_cover_comment(run_kb_msg)
    display_mode = selected_scanner
    if selected_scanner == ALL_MODE:
        display_mode = ", ".join([s for s in SCANNER_TYPE if s != ALL_MODE])
    scan_item.set_cover_comment(f"Mode : {display_mode}")

    if merged_result:
        sheet_list = {}
        scan_item.append_file_items(merged_result, PKG_NAME)

        if need_license:
            if selected_scanner == 'scancode':
                sheet_list["scancode_reference"] = get_license_list_to_print(license_list)
            elif selected_scanner == 'scanoss':
                sheet_list["scanoss_reference"] = get_scanoss_extra_info(scanoss_result)
            elif selected_scanner == 'kb':
                kb_ref = get_kb_reference_to_print(merged_result)
                sheet_list["kb_reference"] = kb_ref
            else:
                sheet_list["scancode_reference"] = get_license_list_to_print(license_list)
                sheet_list["scanoss_reference"] = get_scanoss_extra_info(scanoss_result)
                kb_ref = get_kb_reference_to_print(merged_result)
                sheet_list["kb_reference"] = kb_ref

        if sheet_list:
            scan_item.external_sheets = sheet_list

    if correct_mode:
        success, msg_correct, correct_item = correct_with_yaml(correct_filepath, path_to_scan, scan_item)
        if not success:
            logger.info(f"No correction with yaml: {msg_correct}")
        else:
            scan_item = correct_item
            logger.info("Success to correct with yaml.")
        diagnostics.record("correction", success=success)

    if license_list and any(output_format.startswith("spdx") for output_format in formats):
        matched_texts_by_file = {}
        for matched_license in license_list.values():
            if not matched_license.matched_text:
                continue
            for matched_path in matched_license.files:
                path_key = os.path.normcase(os.path.normpath(matched_path.replace("\\", "/")))
                matched_texts_by_file.setdefault(path_key, []).append(matched_license)

        for file_item in scan_item.file_items.get(PKG_NAME, []):
            path_key = os.path.normcase(os.path.normpath(file_item.source_name_or_path.replace("\\", "/")))
            for oss_item in file_item.oss_items:
                if oss_item.exclude:
                    continue
                for license_name in oss_item.license:
                    for matched_license in matched_texts_by_file.get(path_key, []):
                        declares_license = re.search(
                            r"(?:SPDX[-\s]+License[-\s]+Identifier\s*:\s*|\blicense\s*=\s*['\"]\s*)"
                            + re.escape(license_name) + r"(?=[,'\"\s]|$)",
                            matched_license.matched_text, re.IGNORECASE,
                        )
                        if matched_license.license.casefold() == license_name.casefold() or declares_license:
                            oss_item.license_texts.setdefault(license_name, matched_license.matched_text)
                            break

    finish_time = current_timestamp_utc()
    scan_item.set_cover_finish_time(finish_time)

    diagnostics.record_items("before_folder_merge", scan_item.file_items.get(PKG_NAME, []))
    if merged_result and merge_by_folder:
        _add_pre_merge_sheet(scan_item, PRE_MERGE_SHEET_NAME, get_header_row(SRC_SHEET_NAME), PKG_NAME)
        _merge_start = time.time()
        scan_item.file_items[PKG_NAME] = merge_results_by_folder(scan_item.file_items[PKG_NAME])
        logger.debug(f"[TIMING] merge_results_by_folder: {time.time() - _merge_start:.4f}s")
    diagnostics.record_items("after_folder_merge", scan_item.file_items.get(PKG_NAME, []))

    combined_paths_and_files = [os.path.join(output_path, file) for file in output_files]
    results = []
    for combined_path_and_file, output_extension, output_format in zip(combined_paths_and_files, output_extensions, formats):
        # if need_license and output_extension == _json_ext and "scanoss_reference" in sheet_list:
        #     del sheet_list["scanoss_reference"]
        result = write_output_file(
            combined_path_and_file, output_extension, scan_item, hide_header="", format=output_format,
            scanner_covers=[scan_item.cover]
        )
        diagnostics.record("output", format=output_format, success=result[0], file=os.path.basename(result[2]))
        results.append(result)
    for success, msg, result_file in results:
        final_result_file = result_file.replace(output_path, final_output_path)
        if success:
            logger.info(f"Output file: {final_result_file}")
            for row in scan_item.get_cover_comment():
                logger.info(row)
        else:
            logger.error(f"Fail to generate result file {final_result_file}. msg:({msg})")
    return scan_item


def check_kb_server_reachable(kb_url: str, kb_token: str = "") -> bool:
    for attempt in range(3):
        try:
            request = urllib.request.Request(f"{kb_url}health", method='GET')
            if kb_token:
                request.add_header('Authorization', f'Bearer {kb_token}')
            with urllib.request.urlopen(request, timeout=10, context=create_kb_ssl_context()) as response:
                logger.debug(f"KB server is reachable. Response status: {response.status}")
                return True
        except urllib.error.HTTPError:
            logger.debug("KB server responded (HTTP error), considered reachable")
            return True
        except urllib.error.URLError as e:
            logger.debug(f"KB server is unreachable (timeout or connection error): {e}")
            if attempt < 2:
                time.sleep(1)
            else:
                return False
        except Exception as e:
            logger.debug(f"Unexpected error checking KB server: {e}")
            if attempt < 2:
                time.sleep(1)
            else:
                return False
    return False


def get_kb_reference_to_print(merged_result: list) -> list:
    """
    Build kb_reference sheet rows: file path and URL from _get_origin_url_from_md5_hash.
    :param merged_result: list of SourceItem (merged scan result).
    :return: list of rows, first row is header, rest are [source_path, kb_origin_url].
    """
    rows = [item for item in merged_result if getattr(item, 'kb_origin_url', None)]
    if not rows:
        return [KB_REFERENCE_HEADER]
    rows.sort(key=lambda x: x.source_name_or_path)
    data = [
        [
            item.source_name_or_path,
            item.kb_origin_url,
            str(getattr(item, 'kb_evidence', '') or '')
        ]
        for item in rows
    ]
    data.insert(0, KB_REFERENCE_HEADER)
    return data


def mark_oss_info_correction_files_as_excluded(scan_results: list) -> None:
    for item in scan_results:
        file_name = os.path.basename(item.source_name_or_path).lower()
        if any(re.search(pattern, file_name, re.IGNORECASE) for pattern in SUPPORT_OSS_INFO_FILES):
            item.exclude = True
            item.comment = OSS_INFO_CORRECTION_COMMENT


def _collect_kb_file_hashes(
    scancode_result: list,
    path_to_scan: str,
    excluded_files: set,
    hide_progress: bool,
) -> tuple[list[str], list[tuple[SourceItem, str]]]:
    """Collect MD5 hashes from scancode results and walk targets, plus (extra_item, md5) candidates.

    Skips license/notice files and scancode_result items that already have download_location.
    ScanOSS/SPDX results are merged into scancode_result before this runs.
    """
    file_hashes: list[str] = []
    extra_candidates: list[tuple[SourceItem, str]] = []
    normalize_crlf = sys.platform == "win32"

    for item in scancode_result:
        if item.is_license_text or item.download_location or is_notice_file(item.source_name_or_path):
            item._cached_kb_md5 = ""
            reason = "license_text" if item.is_license_text else (
                "download_present" if item.download_location else "notice_filename"
            )
            diagnostics.record_kb_target(item.source_name_or_path, reason, source="merged_result")
            continue
        item_path = item.source_name_or_path
        if not os.path.isabs(item_path):
            item_path = os.path.join(path_to_scan, item_path)
        reason = _small_file_reason(item_path, normalize_crlf=normalize_crlf)
        if reason:
            # An empty cached hash means this item is checked and not KB-eligible.
            item._cached_kb_md5 = ""
            diagnostics.record_kb_target(item.source_name_or_path, reason, source="merged_result")
            continue
        md5_hash, _wfp = item._get_hash(path_to_scan)
        diagnostics.record_kb_target(item.source_name_or_path, "eligible" if md5_hash else "hash_unavailable",
                                     md5=md5_hash, source="merged_result")
        if md5_hash:
            item._cached_kb_md5 = md5_hash
            file_hashes.append(md5_hash)

    abs_path_to_scan = os.path.abspath(path_to_scan)
    scancode_paths = {item.source_name_or_path for item in scancode_result}

    files_to_scan = []
    for root, _dirs, files in os.walk(path_to_scan):
        for file in files:
            files_to_scan.append(os.path.join(root, file))

    for file_path in tqdm.tqdm(files_to_scan, desc="KB Hashing", disable=hide_progress):
        rel_path = os.path.relpath(file_path, abs_path_to_scan).replace("\\", "/")
        if (rel_path in scancode_paths or rel_path in excluded_files
                or is_excluded_source_filename(rel_path) or is_notice_file(file_path)):
            reason = "already_in_results" if rel_path in scancode_paths else (
                "excluded" if rel_path in excluded_files or is_excluded_source_filename(rel_path) else "notice_filename"
            )
            diagnostics.record_kb_target(rel_path, reason, source="walk")
            continue
        reason = _small_file_reason(file_path, normalize_crlf=normalize_crlf)
        if reason:
            diagnostics.record_kb_target(rel_path, reason, source="walk")
            continue
        extra_item = SourceItem(rel_path)
        md5_hash, _wfp = extra_item._get_hash(path_to_scan)
        diagnostics.record_kb_target(rel_path, "eligible" if md5_hash else "hash_unavailable",
                                     md5=md5_hash, source="walk")
        if md5_hash:
            extra_item._cached_kb_md5 = md5_hash
            file_hashes.append(md5_hash)
            extra_candidates.append((extra_item, md5_hash))

    return file_hashes, extra_candidates


def _lookup_line_ending_fallback(
    items: list[SourceItem], path_to_scan: str, unmatched_hashes: frozenset[str],
    requested_hashes: list[str], origin_urls: dict[str, str], kb_url: str, kb_token: str,
) -> tuple[dict[str, str], Optional[str]]:
    alternate_hashes: dict[str, str] = {}
    with diagnostics.timing("kb_fallback_hashing"):
        for item in items:
            original_hash = item._cached_kb_md5
            if not original_hash or original_hash not in unmatched_hashes or original_hash in alternate_hashes:
                continue
            if original_hash in origin_urls:
                continue
            alternate_hash, reason = item._get_line_ending_fallback_hash(path_to_scan)
            diagnostics.record("kb_fallback_candidate", path=item.source_name_or_path, md5=original_hash,
                               alternate_md5=alternate_hash, reason=reason)
            if alternate_hash and alternate_hash != original_hash:
                alternate_hashes[original_hash] = alternate_hash

    already_requested = set(requested_hashes)
    extra_hashes = list(dict.fromkeys(
        value for value in alternate_hashes.values() if value not in already_requested
    ))
    extra_urls: dict[str, str] = {}
    failure_message = None
    if extra_hashes:
        with diagnostics.timing("kb_fallback_lookup"):
            result = fetch_origin_urls_via_scan_job(extra_hashes, kb_url, kb_token)
        extra_urls = result.origin_urls
        if result.failure_message:
            failure_message = f"line-ending fallback: {result.failure_message}"
            logger.warning("KB line-ending fallback failed: %s", result.failure_message)

    matched_urls = {}
    for original_hash, alternate_hash in alternate_hashes.items():
        origin_url = origin_urls.get(alternate_hash) or extra_urls.get(alternate_hash)
        if origin_url:
            matched_urls[original_hash] = origin_url
            diagnostics.record("kb_fallback_applied", md5=original_hash, alternate_md5=alternate_hash,
                               origin_url=diagnostics.safe_url(origin_url))
    logger.info("KB line-ending fallback: candidates=%d, requested=%d, matched=%d",
                len(alternate_hashes), len(extra_hashes), len(matched_urls))
    diagnostics.record("kb_fallback_summary", candidates=len(alternate_hashes), requested=len(extra_hashes),
                       matched=len(matched_urls), errors=diagnostics.error_summary(failure_message))
    return matched_urls, failure_message


def merge_results(
    scancode_result: list = [], scanoss_result: list = [], spdx_downloads: dict = {},
    path_to_scan: str = "", run_kb: bool = False, manifest_licenses: dict = {},
    excluded_files: set = None, hide_progress: bool = False, kb_url: str = "", kb_token: str = "",
    ui_mode: bool = False
) -> tuple[list, Optional[str], int, int]:

    """
    Merge scanner results and spdx parsing result.

    ScanOSS items for files already present in scancode_result (same path) do not
    replace the ScanCode license; only OSS name, version, and download location
    from ScanOSS are applied. ScanOSS-only files are appended in full.

    When ui_mode is False, items with both empty download location and empty
    license are removed after merging.

    :param scancode_result: list of scancode results in SourceItem.
    :param scanoss_result: list of scanoss results in SourceItem.
    :param spdx_downloads: dictionary of spdx parsed results.
    :param path_to_scan: path to the scanned directory for constructing absolute file paths.
    :param run_kb: if True, load kb result.
    :param excluded_files: set of relative paths to exclude from KB-only file discovery.
    :param kb_url: KB API base URL.
    :param kb_token: KB API bearer token.
    :param ui_mode: if False, drop items with no download location and no license.
    :return: (merged_result, kb failure message, requested file_hash count, returned match count).
    """
    if excluded_files is None:
        excluded_files = set()
    diagnostics.record_items("scancode", scancode_result)
    diagnostics.record_items("scanoss", scanoss_result)

    # Merge ScanOSS into ScanCode results.
    # When ScanCode already detected a license for the same file, keep that license
    # and only load OSS name, version, and download location from ScanOSS.
    # Files found only by ScanOSS are appended as-is (including ScanOSS licenses).
    for scanoss_item in scanoss_result:
        if scanoss_item in scancode_result:
            scancode_item = scancode_result[scancode_result.index(scanoss_item)]
            if scanoss_item.oss_name:
                scancode_item.oss_name = scanoss_item.oss_name
            if scanoss_item.oss_version:
                scancode_item.oss_version = scanoss_item.oss_version
            if scanoss_item.download_location:
                scancode_item.download_location = scanoss_item.download_location
        else:
            scancode_result.append(scanoss_item)

    # If download loc. in SPDX form found, overwrite the scanner result.
    # If scanner result doesn't exist, create a new row.
    if spdx_downloads:
        for file_name, download_location in spdx_downloads.items():
            if file_name in scancode_result:
                merged_result_item = scancode_result[scancode_result.index(file_name)]
                merged_result_item.download_location = download_location
            else:
                new_result_item = SourceItem(file_name)
                new_result_item.download_location = download_location
                scancode_result.append(new_result_item)
    if manifest_licenses:
        for file_name, entry in manifest_licenses.items():
            licenses, or_comment = _split_manifest_license_entry(entry)
            # None: marker-only (keep ScanCode). list (incl. []): overwrite with extracted result.
            keep_scancode_licenses = licenses is None
            license_list = [] if keep_scancode_licenses else licenses
            valid_licenses = [
                lic.strip() for lic in license_list if isinstance(lic, str) and lic.strip()
            ]
            item = _get_or_append_source_item(
                scancode_result, file_name, append=bool(valid_licenses) or ui_mode
            )
            if item is None:
                continue
            item.is_manifest_file = True
            if keep_scancode_licenses:
                continue
            item.licenses = []
            if valid_licenses:
                item.licenses = valid_licenses
            if or_comment:
                item.comment = or_comment

    diagnostics.record_items("before_kb", scancode_result)
    kb_origin_urls: dict[str, str] = {}
    kb_status_message: Optional[str] = None
    kb_requested_count = 0
    kb_returned_count = 0
    fallback_origin_urls: dict[str, str] = {}
    extra_candidates: list[tuple[SourceItem, str]] = []
    if run_kb:
        with diagnostics.timing("kb_hashing"):
            file_hashes, extra_candidates = _collect_kb_file_hashes(
                scancode_result, path_to_scan, excluded_files, hide_progress
            )
        if file_hashes:
            with diagnostics.timing("kb_lookup"):
                kb_details = _fetch_origin_urls_with_misses(file_hashes, kb_url, kb_token)
            kb_result = kb_details.result
            kb_origin_urls = kb_result.origin_urls
            kb_status_message = kb_result.failure_message
            kb_requested_count = kb_result.requested_count
            kb_returned_count = kb_result.returned_count
            if sys.platform == "win32" and kb_details.unmatched_hashes and not kb_status_message:
                fallback_origin_urls, fallback_failure = _lookup_line_ending_fallback(
                    scancode_result + [item for item, _ in extra_candidates], path_to_scan,
                    kb_details.unmatched_hashes, file_hashes, kb_origin_urls, kb_url, kb_token,
                )
                kb_origin_urls.update(fallback_origin_urls)
                kb_returned_count = len(kb_origin_urls)
                if fallback_failure:
                    kb_status_message = fallback_failure
    diagnostics.record("kb_summary", enabled=run_kb, requested=kb_requested_count, returned=kb_returned_count,
                       errors=diagnostics.error_summary(kb_status_message))

    for item in scancode_result:
        item.set_oss_item(path_to_scan, kb_origin_urls=kb_origin_urls)
        if item._cached_kb_md5 in fallback_origin_urls and item.kb_origin_url:
            item.kb_evidence = "line_ending_fallback"

    # Add OSSItem for files in path_to_scan that are not in scancode_result
    # when KB returns an origin URL for their MD5 hash (skip excluded_files)
    if run_kb:
        for extra_item, _md5_hash in extra_candidates:
            extra_item.set_oss_item(path_to_scan, kb_origin_urls=kb_origin_urls)
            if _md5_hash in fallback_origin_urls and extra_item.kb_origin_url:
                extra_item.kb_evidence = "line_ending_fallback"
            if extra_item.download_location:
                scancode_result.append(extra_item)
            else:
                diagnostics.record("result_drop", stage="kb_extra", path=extra_item.source_name_or_path,
                                   md5=_md5_hash, reason="no_usable_origin_url")

    if not ui_mode:
        if diagnostics.enabled():
            for item in scancode_result:
                if _has_empty_download_and_license(item):
                    diagnostics.record("result_drop", stage="filter", path=item.source_name_or_path,
                                       reason="empty_download_and_license")
        scancode_result[:] = [
            item for item in scancode_result
            if not _has_empty_download_and_license(item)
        ]

    diagnostics.record_items("after_kb_filter", scancode_result)
    return scancode_result, kb_status_message, kb_requested_count, kb_returned_count


def _split_manifest_license_entry(entry):
    """Return (licenses, or_comment). or_comment is the unsplit OR expression."""
    if (
        isinstance(entry, tuple)
        and len(entry) == 2
        and isinstance(entry[1], str)
        and (entry[0] is None or isinstance(entry[0], list))
    ):
        return entry[0], entry[1]
    return entry, ""


def _get_or_append_source_item(
    scancode_result: list, file_name: str, append: bool = True
) -> Optional[SourceItem]:
    if file_name in scancode_result:
        return scancode_result[scancode_result.index(file_name)]
    if not append:
        return None
    item = SourceItem(file_name)
    scancode_result.append(item)
    return item


def _has_empty_download_and_license(item: SourceItem) -> bool:
    downloads = item.download_location
    if isinstance(downloads, str):
        has_download = bool(downloads.strip())
    else:
        has_download = bool(downloads) and any(bool(d and str(d).strip()) for d in downloads)

    licenses = item.licenses
    has_license = bool(licenses) and any(bool(lic and str(lic).strip()) for lic in licenses)

    return (not has_download) and (not has_license)


def _finalize_temp_output(
    temp_output_path: str,
    final_output_path: str,
    publish: bool,
    log: Optional[logging.Logger] = None,
) -> bool:
    """Copy scan artifacts from temp dir, then always remove the temp directory."""
    if not temp_output_path or not os.path.isdir(temp_output_path):
        return True
    publish_ok = True
    try:
        if publish:
            shutil.copytree(temp_output_path, final_output_path, dirs_exist_ok=True)
    except Exception as ex:
        publish_ok = False
        if log:
            log.error(f"Failed to publish scan artifacts: {ex}")
    finally:
        try:
            shutil.rmtree(temp_output_path)
        except Exception as ex:
            if log:
                log.debug(f"Failed to cleanup temp output directory: {ex}")
    return publish_ok


def run_scanners(
    path_to_scan: str, output_file_name: str = "",
    write_json_file: bool = False, num_cores: int = -1,
    called_by_cli: bool = True, print_matched_text: bool = False,
    formats: list = [], time_out: int = 120,
    correct_mode: bool = True, correct_filepath: str = "",
    selected_scanner: str = ALL_MODE, path_to_exclude: list = [],
    all_exclude_mode: tuple = (), hide_progress: bool = False,
    kb_url: str = "", kb_token: str = "", merge_by_folder: bool = True,
    ui_mode: bool = False
) -> Tuple[bool, str, 'ScannerItem', list, list]:
    """
    Run Scancode and scanoss.py for the given path.

    :param path_to_scan: path of sourcecode to scan.
    :param output_file_name: path or file name (with path) for the output.
    :param write_json_file: if requested, keep the raw files.
    :param num_cores: number of cores used for scancode scanning.
    :param called_by_cli: if not called by cli, initialize logger.
    :param print_matched_text: if requested, output matched text (only for scancode).
    :param format: output format (excel, csv, opossum).
    :param kb_url: KB API base URL. If empty, read KB_URL environment variable, then use default.
    :param kb_token: KB API bearer token. If empty, read KB_TOKEN environment variable.
    :return success: success or failure of scancode.
    :return result_log["Scan Result"]:
    :return merged_result: merged scan result of scancode and scanoss.
    :return license_list: matched text.(only for scancode)
    """
    global logger

    start_time = current_timestamp_utc()
    file_time = timestamp_for_filename(start_time)
    scancode_result = []
    scanoss_result = []
    merged_result = []
    license_list = []
    spdx_downloads = {}
    result_log = {}
    scan_item = []
    scanoss_skipped = False
    kb_url, kb_token = resolve_kb_config(kb_url, kb_token)

    success, msg, output_path, output_files, output_extensions, formats = check_output_formats_v2(output_file_name, formats)

    if output_path == "":
        output_path = os.getcwd()
    final_output_path = output_path
    output_path = os.path.join(os.path.dirname(output_path), f'.fosslight_temp_{file_time}')
    publish_temp_output = False
    logger = None
    publish_ok = True

    try:
        logger, result_log = init_log(os.path.join(output_path, f"fosslight_log_src_{file_time}.txt"),
                                      True, logging.INFO, logging.DEBUG, PKG_NAME, path_to_scan, path_to_exclude)

        logger.info(f"Tool Info : {result_log['Tool Info']}")

        if '.xlsx' not in output_extensions and print_matched_text:
            logger.warning("-m option is only available for excel.")
            print_matched_text = False

        if success:
            has_sbom_format = any(f.startswith('spdx') or f.startswith('cyclonedx') for f in formats) if formats else False
            if has_sbom_format and merge_by_folder:
                logger.info("SPDX/CycloneDX format does not support merge. Merging is not performed.")
                merge_by_folder = False

            if all_exclude_mode and len(all_exclude_mode) == 4:
                (excluded_path_with_default_exclusion,
                 excluded_path_without_dot,
                 excluded_files,
                 cnt_file_except_skipped) = all_exclude_mode
            else:
                path_to_exclude_with_filename = path_to_exclude
                (excluded_path_with_default_exclusion,
                 excluded_path_without_dot,
                 excluded_files,
                 cnt_file_except_skipped) = get_excluded_paths(
                    path_to_scan, path_to_exclude_with_filename,
                    exclude_filenames=EXCLUDE_FILENAME_SOURCE)
                logger.debug(f"Skipped paths count: {len(excluded_path_with_default_exclusion)}")

            if not selected_scanner:
                selected_scanner = ALL_MODE
            if diagnostics.enabled():
                diagnostics.record_runtime(
                    scanner=selected_scanner, formats=formats, timeout=time_out, requested_cores=num_cores,
                    merge_by_folder=merge_by_folder, ui_mode=ui_mode, correct_mode=correct_mode,
                    raw_results=write_json_file, matched_text=print_matched_text,
                    kb_url=diagnostics.safe_url(kb_url), kb_ssl_verify=kb_ssl_verify_enabled(), exclusions=path_to_exclude,
                    effective_exclusions=excluded_path_with_default_exclusion,
                    scanned_files=cnt_file_except_skipped,
                )
                diagnostics.record_inputs(path_to_scan, set(excluded_files or ()))
            if selected_scanner in ['scancode', ALL_MODE]:
                need_matched_license = print_matched_text or any(
                    output_format.startswith("spdx") for output_format in formats
                )
                with diagnostics.timing("scancode"):
                    success, result_log[RESULT_KEY], scancode_result, license_list = run_scan(
                        path_to_scan, output_file_name, write_json_file, num_cores, True,
                        need_matched_license, formats, called_by_cli, time_out, correct_mode,
                        correct_filepath, path_to_exclude,
                        hide_progress=hide_progress,
                        ui_mode=ui_mode,
                    )
            excluded_files = set(excluded_files) if excluded_files else set()
            if selected_scanner in ['scanoss', ALL_MODE]:
                scanoss_result, scanoss_skipped = run_scanoss_py(
                    path_to_scan, output_path, formats, True, num_cores,
                    excluded_path_with_default_exclusion, excluded_files,
                    write_json_file, hide_progress, timeout=time_out
                )

            run_kb_msg = ""
            if selected_scanner in SCANNER_TYPE:
                run_kb = True if selected_scanner in ['kb', ALL_MODE] else False
                if run_kb:
                    with diagnostics.timing("kb_health"):
                        kb_reachable = check_kb_server_reachable(kb_url, kb_token)
                    if not kb_reachable:
                        run_kb = False
                        run_kb_msg = f"KB({kb_url}) Unreachable"

                spdx_downloads, manifest_licenses = metadata_collector(path_to_scan, excluded_files)
                merged_result, kb_status_message, kb_requested_count, _ = merge_results(
                    scancode_result, scanoss_result, spdx_downloads,
                    path_to_scan, run_kb, manifest_licenses, excluded_files,
                    hide_progress, kb_url, kb_token,
                    ui_mode=ui_mode,
                )
                if kb_status_message:
                    run_kb_msg = f"KB({kb_url}) {kb_status_message}"
                elif run_kb and kb_requested_count > 0:
                    run_kb_msg = f"KB({kb_url}) : Completed"
                mark_oss_info_correction_files_as_excluded(merged_result)
                scan_item = create_report_file(start_time, merged_result, license_list, scanoss_result, selected_scanner,
                                               print_matched_text, output_path, output_files, output_extensions, correct_mode,
                                               correct_filepath, path_to_scan, excluded_path_without_dot, formats,
                                               scanoss_skipped, cnt_file_except_skipped, final_output_path, run_kb_msg,
                                               merge_by_folder)
            else:
                print_help_msg_source_scanner()
                result_log[RESULT_KEY] = "Unsupported scanner"
                success = False
        else:
            result_log[RESULT_KEY] = f"Format error. {msg}"
            success = False

        diagnostics.record("run_complete", success=success)
        publish_temp_output = True
    finally:
        publish_ok = _finalize_temp_output(output_path, final_output_path, publish_temp_output, logger)

    if publish_temp_output and not publish_ok:
        success = False
        prev_msg = result_log.get(RESULT_KEY, "")
        result_log[RESULT_KEY] = (
            f"{prev_msg}, Failed to publish scan artifacts" if prev_msg
            else "Failed to publish scan artifacts"
        )

    if logger:
        if scan_item and not isinstance(scan_item, list):
            result_log["Running time"] = scan_item.cover.running_time
        else:
            finish_time = current_timestamp_utc()
            result_log["Running time"] = format_running_time(start_time, finish_time)
        try:
            logger.info(dump_result_log(result_log))
        except Exception as ex:
            logger.warning(f"Failed to print result log. {ex}")

    return success, result_log.get(RESULT_KEY, ""), scan_item, license_list, scanoss_result


def metadata_collector(path_to_scan: str, excluded_files: set) -> tuple[dict, dict]:
    """
    Collect metadata for merging.

    - Traverse files with exclusions applied
    - spdx_downloads: {rel_path: [download_urls]}
    - manifest_licenses: {rel_path: list[str] | None}
        - list (incl. []): overwrite ScanCode licenses with this result
        - None: marker-only; keep ScanCode licenses

    :return: (spdx_downloads, manifest_licenses)
    """
    abs_path_to_scan = os.path.abspath(path_to_scan)
    spdx_downloads = {}
    manifest_licenses = {}

    for root, dirs, files in os.walk(path_to_scan):
        for file in files:
            file_path = os.path.join(root, file)
            rel_path_file = os.path.relpath(file_path, abs_path_to_scan).replace('\\', '/')
            if rel_path_file in excluded_files or is_excluded_source_filename(rel_path_file):
                continue

            downloads = get_spdx_downloads(file_path)
            if downloads:
                spdx_downloads[rel_path_file] = downloads

            if is_manifest_file(file_path):
                # Preserve None (marker-only); do not coerce with `or []`.
                # (licenses, comment) when OR split the SPDX expression.
                licenses, or_comment = get_manifest_licenses_and_comment(file_path)
                if or_comment:
                    manifest_licenses[rel_path_file] = (licenses, or_comment)
                else:
                    manifest_licenses[rel_path_file] = licenses

    return spdx_downloads, manifest_licenses


if __name__ == '__main__':
    main()
