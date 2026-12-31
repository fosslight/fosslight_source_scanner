#!/usr/bin/env python
# -*- coding: utf-8 -*-
# Copyright (c) 2020 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
import os
import json
import shlex
import subprocess
import pytest
import shutil
import sys
import csv
import glob
import stat
from pathlib import Path

# Add project root to sys.path for importing FL Source modules
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

# Import after sys.path modification to access our custom GPL license functions
# flake8: noqa E402
from fosslight_source._parsing_scancode_file_item import (
    filter_fsf_copyright_from_gpl_license_text,
)

remove_directories = ["test_scan", "test_scan2"]
TEST_FILES_SCAN_DIR = "test_scan"


def _parse_license_tokens(license_value: str) -> set[str]:
    return {token.strip().lower() for token in (license_value or "").split(",") if token.strip()}


def _read_src_csv_rows(csv_path: str) -> list[dict]:
    with open(csv_path, "r", encoding="utf-8") as file:
        return list(csv.DictReader(file, delimiter="\t"))


def _rows_for_source(rows: list[dict], source_name: str) -> list[dict]:
    return [row for row in rows if row.get("Source Path") == source_name]


def _find_scan_csv(output_dir: str) -> str:
    csv_files = sorted(glob.glob(os.path.join(output_dir, "*.csv")))
    assert csv_files, f"No CSV report found under {output_dir}"
    return csv_files[-1]


@pytest.fixture(scope="module", autouse=True)
def setup_test_result_dir():
    print("==============setup==============")
    for dir in remove_directories:
        if os.path.exists(dir):
            shutil.rmtree(dir)

    yield


def run_command(command):
    command = command.strip()
    if command.startswith("fosslight_source"):
        args = shlex.split(command, posix=(os.name != "nt"))[1:]
        if os.environ.get("FOSSLIGHT_USE_LOCAL_SRC"):
            src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
            env = os.environ.copy()
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = src_path if not existing else f"{src_path}{os.pathsep}{existing}"
            cmd = [sys.executable, "-m", "fosslight_source.cli", *args]
            process = subprocess.run(cmd, capture_output=True, text=True, env=env)
        else:
            cmd = ["fosslight_source", *args]
            process = subprocess.run(cmd, capture_output=True, text=True)
    else:
        process = subprocess.run(command, shell=True, capture_output=True, text=True)
    success = process.returncode == 0
    return success, process.stdout if success else process.stderr


def test_filter_fsf_copyright_from_gpl_license_text():
    fsf = "Copyright (c) 2007 Free Software Foundation, Inc."
    other = "Copyright (c) 2020 LG Electronics Inc."
    copyrights = [fsf, other]

    # GPL-family license text: drop FSF boilerplate, keep others
    for licenses in (["gpl-2.0"], ["lgpl-3.0"], ["agpl-3.0"], ["gfdl-1.3"], ["mit", "gpl-3.0"]):
        assert filter_fsf_copyright_from_gpl_license_text(copyrights, licenses, True) == [other]

    # Non-GPL license text, or not license text: keep all
    assert filter_fsf_copyright_from_gpl_license_text(copyrights, ["mit"], True) == copyrights
    assert filter_fsf_copyright_from_gpl_license_text(copyrights, ["gpl-2.0"], False) == copyrights
    assert filter_fsf_copyright_from_gpl_license_text(copyrights, [], True) == copyrights


def test_run():
    scan_success, _ = run_command("fosslight_source -p tests/test_files -j -m -o test_scan")
    scan_exclude_success, _ = run_command("fosslight_source -p tests -e test_files/test cli_test.py -j -m -o test_scan2")
    scan_files = os.listdir("test_scan")
    scan2_files = os.listdir('test_scan2')

    assert scan_success is True, "Test Run: Scan command failed"
    assert scan_exclude_success is True, "Test Run: Exclude command failed"
    assert len(scan_files) > 0, "Test Run: No scan files created in test_scan directory"
    assert len(scan2_files) > 0, "Test Run: No scan files created in test_scan2 directory"


def test_test_files_scan_results():
    os.makedirs(TEST_FILES_SCAN_DIR, exist_ok=True)

    success, msg = run_command(
        f"fosslight_source -p tests/test_files -s scancode -f csv -o {TEST_FILES_SCAN_DIR}/"
    )
    assert success is True, f"Test Run: test_files scan failed: {msg}"

    csv_path = _find_scan_csv(TEST_FILES_SCAN_DIR)
    rows = _read_src_csv_rows(csv_path)

    sample_rows = _rows_for_source(rows, "sample.cpp")
    assert sample_rows, "Test Run: sample.cpp not found in scan result"
    for row in sample_rows:
        licenses = _parse_license_tokens(row.get("License", ""))
        assert "apache-2.0" in licenses, f"sample.cpp missing Apache-2.0 license: {row.get('License')}"
        assert "mit" in licenses, f"sample.cpp missing MIT license: {row.get('License')}"

    temp_rows = _rows_for_source(rows, "temp.cpp")
    assert temp_rows, "Test Run: temp.cpp not found in scan result"
    temp_row = temp_rows[0]
    temp_licenses = _parse_license_tokens(temp_row.get("License", ""))
    assert "apache-2.0" in temp_licenses, f"temp.cpp missing Apache-2.0 license: {temp_row.get('License')}"
    assert (temp_row.get("Copyright Text") or "").strip(), "Test Run: temp.cpp copyright not extracted"


def test_help_command():
    success, msg = run_command("fosslight_source -h")
    assert success is True, f"Test Release: Help command failed :{msg}"


def test_scan_command():
    os.makedirs("test_scan", exist_ok=True)

    success, _ = run_command("fosslight_source -p tests/test_files -o test_scan/scan_result.csv")
    assert success is True, "Test Release: Failed to generate scan result CSV file"

    assert os.path.exists("test_scan/scan_result.csv"), "Test Release: scan_result.csv file not generated"

    with open("test_scan/scan_result.csv", 'r') as file:
        content = file.read()

    assert len(content) > 0, "Test Release: scan_result.csv is empty"
    print(f"Content of scan_result.csv:\n{content}")


def test_exclude_command():
    os.makedirs("test_scan2", exist_ok=True)

    success, _ = run_command(
        "fosslight_source -p tests -e test_files/test cli_test.py -j -m -o test_scan2/scan_exclude_result.csv"
    )
    assert success is True, "Test release: Exclude scan failded"

    assert os.path.exists("test_scan2/scan_exclude_result.csv"), "Test Release: scan_exclude_result.csv file not generated"

    with open("test_scan2/scan_exclude_result.csv", 'r') as file:
        content = file.read()

    assert len(content) > 0, "Test Release: scan_exclude_result.csv is empty"
    print(f"Content of scan_exclude_result.csv:\n{content}")


@pytest.mark.parametrize("output, existing, json_option", [
    ("out", False, "-j"),
    ("out", True, "-j"),
    ("out/", False, "-j"),
    ("out/report.csv", False, "-j"),
    ("out", False, ""),
])
def test_json_command(tmp_path, monkeypatch, output, existing, json_option):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "sample.py").write_text("# SPDX-License-Identifier: MIT\n", encoding="utf-8")
    if existing:
        (tmp_path / "out").mkdir()

    success, msg = run_command(f"fosslight_source -p project -s scancode -c 0 -m {json_option} -o {output}")
    assert success, msg
    raw = tmp_path / "out" / "scancode_raw_result.json"
    if json_option:
        assert any(item["path"] == "sample.py" for item in json.loads(raw.read_text(encoding="utf-8"))["files"])
    else:
        assert not raw.exists()
    if output.endswith(".csv"):
        assert (tmp_path / output).is_file()


@pytest.fixture
def raw_json_cli(tmp_path, monkeypatch):
    from fosslight_source import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("fosslight_util.set_log.init_check_latest_version", lambda *args: None)
    monkeypatch.setattr(sys, "argv", ["fosslight_source", "-s", "scancode", "-j", "-o", "out"])
    return cli


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("existing", [False, True])
def test_publish_preserves_output_permissions(tmp_path, raw_json_cli, existing):
    staging = tmp_path / "staging"
    staging.mkdir(mode=0o700)
    (staging / "report.csv").write_text("report", encoding="utf-8")
    output = tmp_path / "out"
    if existing:
        output.mkdir()
        output.chmod(0o775)
        expected = 0o775
    else:
        reference = tmp_path / "reference"
        reference.mkdir()
        expected = stat.S_IMODE(reference.stat().st_mode)

    assert raw_json_cli._finalize_temp_output(str(staging), str(output), True)
    assert stat.S_IMODE(output.stat().st_mode) == expected
    assert (output / "report.csv").is_file()


def test_file_error_keeps_complete_raw_json(tmp_path, monkeypatch, raw_json_cli):
    results = {"headers": [{"errors": ["Timeout: sample.py"]}], "files": []}

    def scan(*args, **kwargs):
        Path(kwargs["output_json_pp"]).write_text(json.dumps(results), encoding="utf-8")
        return False, results

    monkeypatch.setattr("fosslight_source.run_scancode.cli.run_scan", scan)
    raw_json_cli.main()
    raw = tmp_path / "out" / "scancode_raw_result.json"
    assert json.loads(raw.read_text(encoding="utf-8")) == results


@pytest.mark.parametrize("content", [None, "", '{"files": [', '{}', '{"files": [{}]}'])
def test_failed_raw_json_fails_cli(tmp_path, monkeypatch, caplog, raw_json_cli, content):
    def failed_scan(*args, **kwargs):
        if content is not None:
            Path(kwargs["output_json_pp"]).write_text(content, encoding="utf-8")
        return False, {"files": []}

    monkeypatch.setattr("fosslight_source.run_scancode.cli.run_scan", failed_scan)
    with pytest.raises(SystemExit) as exc:
        raw_json_cli.main()
    assert exc.value.code == 1
    assert "scancode_raw_result.json" in caplog.text
    assert not (tmp_path / "out" / "scancode_raw_result.json").exists()


def test_raw_json_directory_conflict(tmp_path, monkeypatch, caplog, raw_json_cli):
    def scan(*args, **kwargs):
        Path(kwargs["output_json_pp"]).write_text('{"files": []}', encoding="utf-8")
        return True, {"files": []}

    conflict = tmp_path / "out" / "scancode_raw_result.json"
    conflict.mkdir(parents=True)
    monkeypatch.setattr("fosslight_source.run_scancode.cli.run_scan", scan)
    with pytest.raises(SystemExit) as exc:
        raw_json_cli.main()
    assert exc.value.code == 1
    assert "scancode_raw_result.json" in caplog.text
    assert not list(conflict.iterdir())


def test_overlapping_scans_isolate_raw_json(tmp_path, monkeypatch, raw_json_cli):
    monkeypatch.setattr(raw_json_cli, "timestamp_for_filename", lambda start: "20261230_000000")

    def scan(*args, **kwargs):
        if kwargs["output_json_pp"]:
            Path(kwargs["output_json_pp"]).write_text('{"files": []}', encoding="utf-8")
            success, msg, *_ = raw_json_cli.run_scanners(".", "second", selected_scanner="scancode")
            assert success, msg
        return True, {"files": []}

    monkeypatch.setattr("fosslight_source.run_scancode.cli.run_scan", scan)
    success, msg, *_ = raw_json_cli.run_scanners(".", "first", write_json_file=True, selected_scanner="scancode")
    assert success, msg
    assert (tmp_path / "first" / "scancode_raw_result.json").is_file()
    assert not (tmp_path / "second" / "scancode_raw_result.json").exists()
    assert not list(tmp_path.glob(".fosslight_temp_*"))


def test_flake8():
    success, _ = run_command("flake8 -j 4")
    assert success is True, "Flake8: Style check failed"
