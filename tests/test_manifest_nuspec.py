# Copyright (c) 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
"""Tests for .nuspec manifest license extraction."""

from fosslight_source._scan_item import SourceItem, is_manifest_file
from fosslight_source.cli import merge_results
from fosslight_source.run_manifest_extractor import (
    get_licenses_from_nuspec,
    get_manifest_licenses,
    get_manifest_licenses_and_comment,
)

_NUSPEC = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">
  <metadata>
    <id>Example</id>
    <version>1.0.0</version>
    {body}
  </metadata>
</package>
"""


def _write(tmp_path, body):
    path = tmp_path / "Example.nuspec"
    path.write_text(_NUSPEC.format(body=body), encoding="utf-8")
    return path


def test_is_manifest_file_recognizes_nuspec():
    assert is_manifest_file("/tmp/pkg/Example.nuspec") is True
    assert is_manifest_file("/tmp/pkg/Example.NUSPEC") is True


def test_expression_license(tmp_path):
    path = _write(tmp_path, '<license type="expression">MIT</license>')
    assert get_licenses_from_nuspec(str(path)) == ["MIT"]


def test_expression_or(tmp_path):
    path = _write(
        tmp_path,
        '<license type="expression">(BSD-2-Clause OR MIT)</license>',
    )
    assert get_licenses_from_nuspec(str(path)) == ["BSD-2-Clause", "MIT"]


def test_file_license_is_not_read(tmp_path):
    path = _write(tmp_path, '<license type="file">LICENSE.txt</license>')
    assert get_licenses_from_nuspec(str(path)) == []


def test_license_url_on_nuget(tmp_path):
    path = _write(
        tmp_path,
        "<licenseUrl>https://licenses.nuget.org/Apache-2.0</licenseUrl>",
    )
    assert get_licenses_from_nuspec(str(path)) == ["Apache-2.0"]


def test_other_license_url_is_empty(tmp_path):
    path = _write(
        tmp_path,
        "<licenseUrl>https://opensource.org/licenses/MIT</licenseUrl>",
    )
    assert get_licenses_from_nuspec(str(path)) == []


def test_license_url_decodes_expression_and_keeps_plus(tmp_path):
    encoded = _write(
        tmp_path,
        "<licenseUrl>https://licenses.nuget.org/%28MIT%20OR%20Apache-2.0%29</licenseUrl>",
    )
    licenses, comment = get_manifest_licenses_and_comment(str(encoded))
    assert licenses == ["MIT", "Apache-2.0"]
    assert comment == "(MIT OR Apache-2.0)"

    plus = _write(
        tmp_path,
        "<licenseUrl>https://licenses.nuget.org/Apache-2.0+</licenseUrl>",
    )
    assert get_licenses_from_nuspec(str(plus)) == ["Apache-2.0+"]

    embedded = _write(
        tmp_path,
        "<licenseUrl>https://example.org/?target=https://licenses.nuget.org/MIT</licenseUrl>",
    )
    assert get_licenses_from_nuspec(str(embedded)) == []


def test_get_manifest_licenses_dispatches_nuspec(tmp_path):
    path = _write(tmp_path, '<license type="expression">Apache-2.0</license>')
    assert get_manifest_licenses(str(path)) == ["Apache-2.0"]


def test_or_split_keeps_original_expression_for_comment(tmp_path):
    path = _write(tmp_path, '<license type="expression">(BSD-2-Clause OR MIT)</license>')
    licenses, comment = get_manifest_licenses_and_comment(str(path))
    assert licenses == ["BSD-2-Clause", "MIT"]
    assert comment == "(BSD-2-Clause OR MIT)"


def test_double_pipe_is_written_as_or(tmp_path):
    path = _write(tmp_path, '<license type="expression">(MIT||Apache-2.0)</license>')
    licenses, comment = get_manifest_licenses_and_comment(str(path))
    assert licenses == ["MIT", "Apache-2.0"]
    assert comment == "(MIT OR Apache-2.0)"


def test_and_split_has_no_comment(tmp_path):
    path = _write(tmp_path, '<license type="expression">MIT AND Apache-2.0</license>')
    licenses, comment = get_manifest_licenses_and_comment(str(path))
    assert licenses == ["MIT", "Apache-2.0"]
    assert comment == ""


def test_or_inside_license_id_is_not_a_comment(tmp_path):
    path = _write(tmp_path, '<license type="expression">GPL-2.0-or-later</license>')
    licenses, comment = get_manifest_licenses_and_comment(str(path))
    assert licenses == ["GPL-2.0-or-later"]
    assert comment == ""


def test_merge_writes_or_expression_to_comment():
    merged, _, _, _ = merge_results(
        scancode_result=[],
        manifest_licenses={
            "pkg/Example.nuspec": (["BSD-2-Clause", "MIT"], "(BSD-2-Clause OR MIT)")
        },
    )
    assert len(merged) == 1
    assert merged[0].comment == "(BSD-2-Clause OR MIT)"
    assert merged[0].is_manifest_file is True


def test_merge_and_expression_leaves_comment_empty():
    item = SourceItem("pkg/Example.nuspec")
    merged, _, _, _ = merge_results(
        scancode_result=[item],
        manifest_licenses={"pkg/Example.nuspec": ["MIT", "Apache-2.0"]},
    )
    assert merged[0].comment == ""
    assert merged[0].licenses == ["Apache-2.0", "MIT"]
