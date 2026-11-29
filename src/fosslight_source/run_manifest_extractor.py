#!/usr/bin/env python
# -*- coding: utf-8 -*-
# Copyright (c) 2025 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
import os
import json
import re
import logging
import contextvars
from typing import Optional
from urllib.parse import unquote, urlparse
from defusedxml.ElementTree import parse as parse_xml
from fosslight_util.get_pom_license import get_license_from_pom
import fosslight_util.constant as constant

logger = logging.getLogger(constant.LOGGER_NAME)
_OR_OPERATOR = re.compile(r'\s+OR\s+|\|\|', re.IGNORECASE)
# Set only while get_manifest_licenses_and_comment runs, so each SPDX split
# can keep the original expression without changing extractor return values.
_or_expression_comments: contextvars.ContextVar[Optional[list[str]]] = contextvars.ContextVar(
    "manifest_or_expression_comments", default=None
)


def _split_spdx_expression(value: str) -> list[str]:
    text = (value or "").strip()
    comments = _or_expression_comments.get()
    if comments is not None and text and _OR_OPERATOR.search(text):
        comment = re.sub(r'\s*\|\|\s*', ' OR ', text).strip()
        if comment not in comments:
            comments.append(comment)
    parts = re.split(r'\s+(?:OR|AND)\s+|[|]{2}|&&', text, flags=re.IGNORECASE)
    tokens: list[str] = []
    for part in parts:
        token = part.strip().strip('()')
        if token:
            tokens.append(token)
    unique: list[str] = []
    for t in tokens:
        if t not in unique:
            unique.append(t)
    return unique


def get_licenses_from_package_json(file_path: str) -> list[str]:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as ex:
        logger.info(f"Failed to read package.json {file_path}: {ex}")
        return []

    if not isinstance(data, dict):
        return []

    licenses: list[str] = []
    license_field = data.get('license')

    if isinstance(license_field, str):
        value = license_field.strip()
        if value.upper().startswith('SEE LICENSE IN'):
            return []
        licenses.extend(_split_spdx_expression(value))
    elif isinstance(license_field, dict):
        type_val = license_field.get('type')
        if isinstance(type_val, str):
            type_val = type_val.strip()
            if type_val:
                licenses.append(type_val)

    if not licenses:
        legacy = data.get('licenses')
        if isinstance(legacy, list):
            for item in legacy:
                if isinstance(item, str):
                    token = item.strip()
                    if token:
                        licenses.append(token)
                elif isinstance(item, dict):
                    t = item.get('type')
                    if isinstance(t, str):
                        t = t.strip()
                        if t:
                            licenses.append(t)

    unique: list[str] = []
    for lic in licenses:
        if lic not in unique:
            unique.append(lic)
    return unique


def get_licenses_from_composer_json(file_path: str) -> list[str]:
    """Extract licenses from Composer ``composer.json`` ``license`` field.

    Composer schema allows a string or an array of strings
    (SPDX identifiers / expressions).
    """
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as ex:
        logger.info(f"Failed to read composer.json {file_path}: {ex}")
        return []

    if not isinstance(data, dict):
        return []

    licenses: list[str] = []
    license_field = data.get('license')

    def append_license_value(value) -> None:
        if isinstance(value, str):
            token = value.strip()
            if token:
                licenses.extend(_split_spdx_expression(token))
        elif isinstance(value, list):
            for item in value:
                append_license_value(item)

    append_license_value(license_field)

    unique: list[str] = []
    for lic in licenses:
        if lic not in unique:
            unique.append(lic)
    return unique


def _is_setup_cfg_license_file_ref(value: str) -> bool:
    """True when setup.cfg license points at a LICENSE file name, not an SPDX id."""
    return value.strip().upper() == 'LICENSE'


def get_licenses_from_setup_cfg(file_path: str) -> list[str]:
    try:
        import configparser
        parser = configparser.ConfigParser()
        parser.read(file_path, encoding='utf-8')
        if parser.has_section('metadata'):
            license_value = parser.get('metadata', 'license', fallback='').strip()
            if license_value:
                # license = LICENSE is a file reference; treat as empty (clears ScanCode on merge).
                if _is_setup_cfg_license_file_ref(license_value):
                    return []
                return _split_spdx_expression(license_value)
    except Exception as ex:
        logger.info(f"Failed to parse setup.cfg with configparser for {file_path}: {ex}")

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        meta_match = re.search(r'^\s*\[metadata\]\s*(.*?)(?=^\s*\[|\Z)', content, flags=re.MULTILINE | re.DOTALL)
        if not meta_match:
            return []
        block = meta_match.group(1)
        m = re.search(r'^\s*license\s*=\s*(.+)$', block, flags=re.MULTILINE)
        if not m:
            return []
        val = m.group(1).strip()
        if (len(val) >= 2) and ((val[0] == val[-1]) and val[0] in ('"', "'")):
            val = val[1:-1].strip()
        if not val:
            return []
        if _is_setup_cfg_license_file_ref(val):
            return []
        return _split_spdx_expression(val)
    except Exception as ex:
        logger.info(f"Failed to parse setup.cfg {file_path} via regex fallback: {ex}")
        return []


def get_licenses_from_setup_py(file_path: str) -> list[str]:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as ex:
        logger.info(f"Failed to read setup.py {file_path}: {ex}")
        return []

    match = re.search(r'license\s*=\s*([\'"]{1,3})(.+?)\1', content, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return []
    value = match.group(2).strip()
    if not value:
        return []

    return _split_spdx_expression(value)


def get_licenses_from_pyproject_toml(file_path: str) -> list[str]:
    try:
        data = None
        try:
            import tomllib as toml_loader  # Python 3.11+
            with open(file_path, 'rb') as f:
                data = toml_loader.load(f)
        except Exception:
            try:
                import tomli as toml_loader  # Backport
                with open(file_path, 'rb') as f:
                    data = toml_loader.load(f)
            except Exception:
                data = None

        if isinstance(data, dict):
            project_tbl = data.get('project')
            if isinstance(project_tbl, dict) and 'license' in project_tbl:
                license_value = project_tbl.get('license')
                if isinstance(license_value, str) and license_value.strip():
                    return [license_value.strip()]
                if isinstance(license_value, dict):
                    text_value = license_value.get('text')
                    if isinstance(text_value, str) and text_value.strip():
                        return [text_value.strip()]
                    if license_value.get('file'):
                        return []
                return []

            tool_tbl = data.get('tool')
            if isinstance(tool_tbl, dict):
                poetry_tbl = tool_tbl.get('poetry')
                if isinstance(poetry_tbl, dict):
                    poetry_license = poetry_tbl.get('license')
                    if isinstance(poetry_license, str) and poetry_license.strip():
                        return [poetry_license.strip()]
            # Structured parse succeeded; do not re-read/regex the same file.
            return []
    except Exception as ex:
        logger.info(f"Failed to parse pyproject.toml via toml parser for {file_path}: {ex}")

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        project_match = re.search(r'^\s*\[project\]\s*(.*?)(?=^\s*\[|\Z)', content, flags=re.MULTILINE | re.DOTALL)
        if project_match:
            block = project_match.group(1)
            project_license_declared = re.search(r'^\s*license\s*=', block, flags=re.MULTILINE)
            if project_license_declared:
                m = re.search(r'^\s*license\s*=\s*(?P<q>"""|\'\'\'|"|\')(?P<val>.*?)(?P=q)', block,
                              flags=re.MULTILINE | re.DOTALL)
                if m:
                    val = m.group('val').strip()
                    if val:
                        return [val]
                m2 = re.search(r'^\s*license\s*=\s*\{[^}]*?\btext\s*=\s*(?P<q>"""|\'\'\'|"|\')(?P<val>.*?)(?P=q)',
                               block, flags=re.MULTILINE | re.DOTALL)
                if m2:
                    val = m2.group('val').strip()
                    if val:
                        return [val]
                return []

        poetry_match = re.search(
            r'^\s*\[tool\.poetry\]\s*(.*?)(?=^\s*\[|\Z)',
            content,
            flags=re.MULTILINE | re.DOTALL,
        )
        if poetry_match:
            poetry_block = poetry_match.group(1)
            poetry_license = re.search(
                r'^\s*license\s*=\s*(?P<q>"""|\'\'\'|"|\')(?P<val>.*?)(?P=q)',
                poetry_block,
                flags=re.MULTILINE | re.DOTALL,
            )
            if poetry_license:
                val = poetry_license.group('val').strip()
                if val:
                    return [val]
    except Exception as ex:
        logger.info(f"Failed to parse pyproject.toml {file_path}: {ex}")
        return []
    return []


def get_licenses_from_podspec(file_path: str) -> list[str]:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as ex:
        logger.info(f"Failed to read podspec {file_path}: {ex}")
        return []

    m = re.search(r'\blicense\s*=\s*([\'"])(.+?)\1', content, flags=re.IGNORECASE)
    if m:
        value = m.group(2).strip()
        if value:
            return _split_spdx_expression(value)

    m = re.search(r'\blicense\s*=\s*\{[^}]*?:type\s*=>\s*([\'"])(.+?)\1', content, flags=re.IGNORECASE | re.DOTALL)
    if m:
        value = m.group(2).strip()
        if value:
            return _split_spdx_expression(value)

    m = re.search(r'\blicense\s*=\s*\{[^}]*?:type\s*=>\s*:(\w+)', content, flags=re.IGNORECASE | re.DOTALL)
    if m:
        value = m.group(1).strip()
        if value:
            return _split_spdx_expression(value)

    m = re.search(r'\blicense\s*=\s*:(\w+)', content, flags=re.DOTALL | re.IGNORECASE)
    if m:
        value = m.group(1).strip()
        if value:
            return _split_spdx_expression(value)

    return []


def get_licenses_from_cargo_toml(file_path: str) -> list[str]:
    try:
        data = None
        try:
            import tomllib as toml_loader  # Python 3.11+
            with open(file_path, 'rb') as f:
                data = toml_loader.load(f)
        except Exception:
            try:
                import tomli as toml_loader  # Backport
                with open(file_path, 'rb') as f:
                    data = toml_loader.load(f)
            except Exception:
                data = None

        if isinstance(data, dict):
            package_tbl = data.get('package') or {}
            license_value = package_tbl.get('license')
            if isinstance(license_value, str) and license_value.strip():
                return _split_spdx_expression(license_value.strip())
            if package_tbl.get('license-file'):
                return []
    except Exception as ex:
        logger.info(f"Failed to parse Cargo.toml via toml parser for {file_path}: {ex}")

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        pkg_match = re.search(r'^\s*\[package\]\s*(.*?)(?=^\s*\[|\Z)', content, flags=re.MULTILINE | re.DOTALL)
        if not pkg_match:
            return []
        block = pkg_match.group(1)
        m = re.search(r'^\s*license\s*=\s*(?P<q>"""|\'\'\'|"|\')(?P<val>.*?)(?P=q)', block, flags=re.MULTILINE | re.DOTALL)
        if m:
            val = m.group('val').strip()
            if val:
                return _split_spdx_expression(val)
        m2 = re.search(r'^\s*license-file\s*=\s*(?:"""|\'\'\'|"|\')(.*?)(?:"""|\'\'\'|"|\')', block,
                       flags=re.MULTILINE | re.DOTALL)
        if m2:
            return []
    except Exception as ex:
        logger.info(f"Failed to parse Cargo.toml {file_path}: {ex}")
        return []
    return []


def get_licenses_from_huggingface_metadata(file_path: str) -> list[str]:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as ex:
        logger.info(f"Failed to read huggingface_hub_metadata.json {file_path}: {ex}")
        return []

    if not isinstance(data, dict):
        return []

    licenses: list[str] = []

    def append_license(value):
        if isinstance(value, str):
            token = value.strip()
            if token and token not in licenses:
                licenses.append(token)
        elif isinstance(value, list):
            for item in value:
                append_license(item)

    # Hugging Face model API commonly returns top-level `license`
    append_license(data.get('license'))

    # Some metadata may include cardData/license variants
    card_data = data.get('cardData')
    if isinstance(card_data, dict):
        append_license(card_data.get('license'))
        append_license(card_data.get('licenses'))

    # Many Hub API responses expose license only via tags, e.g. "license:apache-2.0".
    tags = data.get('tags')
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str):
                prefix = 'license:'
                if tag.lower().startswith(prefix):
                    append_license(tag[len(prefix):].strip())

    return licenses


def get_licenses_from_nuspec(file_path: str) -> list[str]:
    """Extract licenses from a NuGet .nuspec manifest.

    type="expression" is an SPDX expression. type="file" names a packaged
    license file and returns [] without reading that file. When license is
    absent, a licenses.nuget.org licenseUrl contributes its SPDX id.
    """
    try:
        root = parse_xml(file_path).getroot()
    except Exception as ex:
        logger.info(f"Failed to read nuspec {file_path}: {ex}")
        return []

    license_el = None
    license_url_el = None
    for el in root.iter():
        name = el.tag.rsplit('}', 1)[-1] if isinstance(el.tag, str) else ''
        if name == 'license' and license_el is None:
            license_el = el
        elif name == 'licenseUrl' and license_url_el is None:
            license_url_el = el

    if license_el is not None:
        license_type = (license_el.get('type') or '').strip().lower()
        text = (license_el.text or '').strip()
        if license_type == 'file' or not text or text.upper() == 'UNLICENSED':
            return []
        if license_type not in ('expression', ''):
            return []
        return _split_spdx_expression(text)

    if license_url_el is None:
        return []
    return _licenses_from_nuget_license_url(license_url_el.text or '')


def _licenses_from_nuget_license_url(url: str) -> list[str]:
    parsed = urlparse((url or '').strip())
    if parsed.hostname != 'licenses.nuget.org':
        return []
    # unquote, not unquote_plus: '+' belongs to SPDX ids such as Apache-2.0+.
    token = unquote(parsed.path.lstrip('/').split('/', 1)[0]).strip()
    if not token or token.upper() == 'UNLICENSED':
        return []
    return _split_spdx_expression(token)


def get_manifest_licenses_and_comment(file_path: str) -> tuple[Optional[list[str]], str]:
    """Licenses plus the original expression when an OR operator split it."""
    comments: list[str] = []
    token = _or_expression_comments.set(comments)
    try:
        licenses = get_manifest_licenses(file_path)
    finally:
        _or_expression_comments.reset(token)
    return licenses, ", ".join(comments)


def get_manifest_licenses(file_path: str) -> Optional[list[str]]:
    """Extract licenses from a manifest file.

    Returns:
        list[str]: licenses to apply in merge (empty list clears ScanCode licenses).
        None: marker-only manifest; merge sets is_manifest_file and keeps ScanCode licenses.
    """
    if os.path.basename(file_path).lower() == 'android.bp':
        return None
    if file_path.endswith('.pom'):
        try:
            pom_licenses = get_license_from_pom(group_id='', artifact_id='', version='', pom_path=file_path, check_parent=True)
            if not pom_licenses:
                return []
            return [x.strip() for x in pom_licenses.split(', ') if x.strip()]
        except Exception as ex:
            logger.info(f"Failed to extract license from POM {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower().endswith('.nuspec'):
        try:
            return get_licenses_from_nuspec(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from nuspec {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'package.json':
        try:
            return get_licenses_from_package_json(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from package.json {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'composer.json':
        try:
            return get_licenses_from_composer_json(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from composer.json {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'setup.cfg':
        try:
            return get_licenses_from_setup_cfg(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from setup.cfg {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'setup.py':
        try:
            return get_licenses_from_setup_py(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from setup.py {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'pyproject.toml':
        try:
            return get_licenses_from_pyproject_toml(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from pyproject.toml {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower().endswith('.podspec'):
        try:
            return get_licenses_from_podspec(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from podspec {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'cargo.toml':
        try:
            return get_licenses_from_cargo_toml(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from Cargo.toml {file_path}: {ex}")
            return []
    elif os.path.basename(file_path).lower() == 'huggingface_hub_metadata.json':
        try:
            return get_licenses_from_huggingface_metadata(file_path)
        except Exception as ex:
            logger.info(f"Failed to extract license from huggingface_hub_metadata.json {file_path}: {ex}")
            return []
    return []
