# Copyright (c) 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
"""Tests for .nuspec manifest license extraction."""

from fosslight_source._scan_item import is_manifest_file
from fosslight_source.run_manifest_extractor import (
    get_licenses_from_nuspec,
    get_manifest_licenses,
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


def test_get_manifest_licenses_dispatches_nuspec(tmp_path):
    path = _write(tmp_path, '<license type="expression">Apache-2.0</license>')
    assert get_manifest_licenses(str(path)) == ["Apache-2.0"]
