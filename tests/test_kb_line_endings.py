# Copyright (c) 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0

import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from fosslight_source import _kb_client
from fosslight_source._scan_item import SourceItem
from fosslight_source.cli import _lookup_line_ending_fallback, merge_results

LF = b"int example = 42;\n" * 20
CRLF = LF.replace(b"\n", b"\r\n")
LF_HASH = hashlib.md5(LF).hexdigest()
CRLF_HASH = hashlib.md5(CRLF).hexdigest()


def _scan(tmp_path, second_file, *, edit_first=False):
    (tmp_path / "a.c").write_bytes(CRLF)
    (tmp_path / "b.c").write_bytes(second_file)
    jobs = []

    def request(*args, payload=None, **kwargs):
        if payload:
            jobs.append(payload["file_hashes"])
            if edit_first and len(jobs) == 1:
                (tmp_path / "a.c").write_bytes(CRLF + b"edited")
            return {"job_id": "1"}
        return {"status": "completed", "results": [
            {"file_hash": h, "success": h == LF_HASH, "output": "https://example.com/src" if h == LF_HASH else ""}
            for h in jobs[-1]
        ]}

    with patch("sys.platform", "win32"), patch.object(_kb_client, "_kb_request", request):
        items, message, _, _ = merge_results([SourceItem("a.c")], path_to_scan=str(tmp_path), run_kb=True, hide_progress=True)
    assert message is None
    return jobs, {i.source_name_or_path: i.kb_evidence for i in items}


def test_fallback_skips_changed_duplicate(tmp_path):
    jobs, evidence = _scan(tmp_path, CRLF, edit_first=True)
    assert jobs == [[CRLF_HASH], [LF_HASH]]
    assert evidence == {"b.c": "line_ending_fallback"}


def test_fallback_reuses_exact_match(tmp_path):
    jobs, evidence = _scan(tmp_path, LF)
    assert jobs == [[CRLF_HASH, LF_HASH]]
    assert evidence == {"a.c": "line_ending_fallback", "b.c": "exact_match"}


def test_errors_and_rate_limits_exclude_retries():
    rows = [{"file_hash": "miss", "success": False}, {"file_hash": "error", "success": False, "message": "failed"}]
    for skipped, expected in [(0, {"miss"}), (1, set())]:
        responses = [{"job_id": "1", "skipped": skipped}, {"status": "completed", "results": rows}]
        misses = set()
        with patch.object(_kb_client, "_kb_request", side_effect=responses):
            _kb_client.fetch_origin_urls_via_scan_job(["miss", "error"], "", "", unmatched_hashes=misses)
        assert misses == expected


def test_fallback_failure_message_keeps_first_job_matches():
    item = SourceItem("a.c")
    item._cached_kb_md5 = CRLF_HASH
    first_job_urls = {"first-match": "https://example.com/src"}
    fallback_result = SimpleNamespace(origin_urls={}, failure_message="scan job failed")

    with patch.object(item, "_get_line_ending_fallback_hash", return_value=LF_HASH), patch(
        "fosslight_source.cli.fetch_origin_urls_via_scan_job",
        return_value=fallback_result,
    ):
        count, message = _lookup_line_ending_fallback(
            [item], "", {CRLF_HASH}, [CRLF_HASH], first_job_urls, "", ""
        )

    assert count == 0
    assert message == "line-ending fallback incomplete (first-job matches kept): scan job failed"
    assert first_job_urls == {"first-match": "https://example.com/src"}
