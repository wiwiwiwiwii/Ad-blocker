#!/usr/bin/env python3
"""Static validator for Extra-AdBlock.stoverride.

Checks YAML syntax, tab indentation, duplicate keys, Stash schema,
deduplication, known URL rewrite actions, regex syntax, HTTPS MITM coverage,
and unused MITM hosts. Never modifies any file.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import fnmatch
from pathlib import Path
import re
import sys
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OVERRIDE = REPO_ROOT / "Extra-AdBlock.stoverride"

KNOWN_RULE_TYPES = frozenset(
    {
        "DOMAIN",
        "DOMAIN-SUFFIX",
        "DOMAIN-KEYWORD",
        "DOMAIN-SET",
        "IP-CIDR",
        "IP-CIDR6",
        "IP-ASN",
        "GEOIP",
        "PROCESS-NAME",
        "RULE-SET",
        "URL-REGEX",
        "USER-AGENT",
        "DST-PORT",
        "SRC-IP-CIDR",
        "SRC-PORT",
        "NETWORK",
        "AND",
        "OR",
        "NOT",
        "MATCH",
        "FINAL",
    }
)

KNOWN_REJECT_ACTIONS = frozenset(
    {
        "reject",
        "reject-200",
        "reject-img",
        "reject-dict",
        "reject-array",
        "reject-tinygif",
        "reject-drop",
        "reject-no-drop",
    }
)

KNOWN_REWRITE_ACTIONS = KNOWN_REJECT_ACTIONS | frozenset({"302", "307", "header"})
KNOWN_SCRIPT_TYPES = frozenset({"request", "response"})

MITM_HOST_RE = re.compile(r"^-?[a-zA-Z0-9*._-]+(?::(?:\d+|\*))?$")
SCHEME_HTTPS_RE = re.compile(r"^\^?https(\?)?:(?:\\/|/){2}")
SCHEME_HTTP_ONLY_RE = re.compile(r"^\^?http:(?:\\/|/){2}")
TRAILING_PORT_RE = re.compile(r"(?:\(\?:(?::\d+|:\\d\+|:\[0-9\]\+)\)\?|:(?:\d+|\\d\+|\*))$")
NON_443_PORT_RE = re.compile(r":(?:\\d\+|(?!443\b)\d+)$")


@dataclass(frozen=True)
class ExtractedHost:
    """Host patterns extracted from a URL regex along with port diagnostics."""

    is_https: bool
    host_patterns: tuple[str, ...]
    has_non_443_port: bool


@dataclass
class ValidationReport:
    """Structured validation outcome."""

    version: str = "<missing>"
    domain_rules_count: int = 0
    mitm_hosts_count: int = 0
    url_rewrites_count: int = 0
    scripts_count: int = 0
    script_providers_count: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class DuplicateKeyError(yaml.YAMLError):
    """Raised when duplicate mapping keys are detected in YAML."""


class _StrictSafeLoader(yaml.SafeLoader):
    """SafeLoader subclass that rejects duplicate keys in any YAML mapping."""


def _construct_mapping_no_duplicates(
    loader: _StrictSafeLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            line = key_node.start_mark.line + 1
            raise DuplicateKeyError(f"Duplicate YAML key {key!r} at line {line}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_no_duplicates,
)


def load_yaml_strict(text: str) -> Any:
    """Parse YAML text while rejecting duplicate mapping keys."""
    return yaml.load(text, Loader=_StrictSafeLoader)


def _split_host_segment(remainder: str) -> str:
    """Extract the host+port portion of a URL regex before the path delimiter."""
    depth = 0
    escaped = False
    i = 0
    length = len(remainder)
    while i < length:
        ch = remainder[i]
        if escaped:
            if ch in "/?" and depth == 0:
                return remainder[: i - 1]
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0 and ch in "/$":
            return remainder[:i]
        i += 1
    return remainder


def _find_top_group(expr: str) -> tuple[int, int, bool] | None:
    """Find the first non-capturing/capturing group (start, end, is_optional)."""
    start = expr.find("(")
    if start == -1:
        return None
    depth = 0
    escaped = False
    for idx in range(start, len(expr)):
        ch = expr[idx]
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                is_opt = idx + 1 < len(expr) and expr[idx + 1] == "?"
                return start, idx, is_opt
    return None


def _split_top_alternations(inner: str) -> list[str]:
    """Split a group interior by top-level `|` operators."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf))
    return parts


def _expand_host_expr(expr: str, limit: int = 32) -> list[str]:
    """Expand finite regex alternations and optional groups in a host regex."""
    group = _find_top_group(expr)
    if group is None:
        return [expr]
    start, end, is_opt = group
    inner = expr[start + 1 : end]
    if inner.startswith("?:"):
        inner = inner[2:]
    alts = _split_top_alternations(inner)
    if is_opt:
        alts.append("")
    prefix = expr[:start]
    suffix = expr[end + (2 if is_opt else 1) :]
    expanded: list[str] = []
    for alt in alts:
        for item in _expand_host_expr(prefix + alt + suffix, limit=limit):
            expanded.append(item)
            if len(expanded) >= limit:
                return expanded
    return expanded


def _normalize_host_pattern(raw_host: str) -> str:
    """Convert regex wildcards and escaped dots in a host expression into glob form."""
    text = raw_host.replace(r"\.", ".")
    text = re.sub(r"\[[^\]]+\][+*?]?", "*", text)
    text = re.sub(r"\\[dws][+*?]?", "*", text)
    text = re.sub(r"\.[+*]", "*", text)
    text = re.sub(r"\*+", "*", text)
    return text.strip().lower()


def extract_https_host_patterns(pattern: str) -> ExtractedHost:
    """Extract target host glob patterns and HTTPS status from a Stash URL regex."""
    if SCHEME_HTTP_ONLY_RE.match(pattern):
        return ExtractedHost(is_https=False, host_patterns=(), has_non_443_port=False)
    match = SCHEME_HTTPS_RE.match(pattern)
    if not match:
        return ExtractedHost(is_https=False, host_patterns=(), has_non_443_port=False)

    remainder = pattern[match.end() :]
    host_seg = _split_host_segment(remainder)
    has_non_443_port = bool(NON_443_PORT_RE.search(host_seg))
    host_no_port = TRAILING_PORT_RE.sub("", host_seg)
    candidates = [_normalize_host_pattern(item) for item in _expand_host_expr(host_no_port)]
    deduped = tuple(dict.fromkeys(h for h in candidates if h))
    return ExtractedHost(
        is_https=True,
        host_patterns=deduped,
        has_non_443_port=has_non_443_port,
    )


def strip_mitm_port(mitm_entry: str) -> str:
    """Strip optional port suffix from a MITM host string and lowercase it."""
    host = mitm_entry.strip().lower()
    if ":" in host:
        host = host.split(":", 1)[0]
    return host


def host_covered_by_mitm(host_pattern: str, mitm_hosts: list[str]) -> bool:
    """Return True if host_pattern is covered by at least one active MITM entry."""
    for raw in mitm_hosts:
        if raw.startswith("-"):
            continue
        mitm_host = strip_mitm_port(raw)
        if fnmatch.fnmatchcase(host_pattern, mitm_host):
            return True
    return False


def _validate_tabs(text: str, report: ValidationReport) -> None:
    for line_no, line in enumerate(text.splitlines(), start=1):
        if "\t" in line:
            report.errors.append(f"Tab indentation detected at line {line_no}")


def _validate_rules(rules: Any, report: ValidationReport) -> set[str]:
    if not isinstance(rules, list):
        report.errors.append("Top-level 'rules' must be a list")
        return set()

    report.domain_rules_count = len(rules)
    seen: set[str] = set()
    rejected_domains: set[str] = set()
    for idx, rule in enumerate(rules, start=1):
        if not isinstance(rule, str) or not rule.strip():
            report.errors.append(f"rules[{idx}] must be a non-empty string")
            continue
        parts = [p.strip() for p in rule.split(",")]
        rule_type = parts[0].upper()
        if rule_type not in KNOWN_RULE_TYPES or len(parts) < 2:
            report.errors.append(f"rules[{idx}] has invalid Stash rule syntax: {rule!r}")
            continue
        norm = ",".join([rule_type] + [p.lower() for p in parts[1:]])
        if norm in seen:
            report.errors.append(f"Duplicate rule in rules[{idx}]: {rule!r}")
        seen.add(norm)
        if rule_type == "DOMAIN" and len(parts) >= 3 and parts[2].upper().startswith("REJECT"):
            rejected_domains.add(parts[1].lower())
    return rejected_domains


def _validate_mitm(mitm: Any, report: ValidationReport) -> list[str]:
    if not isinstance(mitm, list):
        report.errors.append("'http.mitm' must be a list")
        return []

    report.mitm_hosts_count = len(mitm)
    seen: set[str] = set()
    valid_hosts: list[str] = []
    for idx, host in enumerate(mitm, start=1):
        if not isinstance(host, str) or not host.strip():
            report.errors.append(f"http.mitm[{idx}] must be a non-empty string")
            continue
        cleaned = host.strip()
        if not MITM_HOST_RE.match(cleaned):
            report.errors.append(f"http.mitm[{idx}] has invalid hostname format: {cleaned!r}")
        key = cleaned.lower()
        if key in seen:
            report.errors.append(f"Duplicate MITM host at http.mitm[{idx}]: {cleaned!r}")
        seen.add(key)
        valid_hosts.append(cleaned)
    return valid_hosts


def _validate_url_rewrites(
    rewrites: Any,
    mitm_hosts: list[str],
    rejected_domains: set[str],
    used_mitm: set[str],
    report: ValidationReport,
) -> None:
    if not isinstance(rewrites, list):
        report.errors.append("'http.url-rewrite' must be a list")
        return

    report.url_rewrites_count = len(rewrites)
    seen_entries: set[str] = set()
    seen_patterns: set[str] = set()

    for idx, entry in enumerate(rewrites, start=1):
        if not isinstance(entry, str) or not entry.strip():
            report.errors.append(f"http.url-rewrite[{idx}] must be a non-empty string")
            continue
        cleaned = entry.strip()
        if cleaned in seen_entries:
            report.errors.append(f"Duplicate url-rewrite at index {idx}: {cleaned!r}")
        seen_entries.add(cleaned)

        tokens = cleaned.split()
        if len(tokens) != 3:
            report.errors.append(
                f"http.url-rewrite[{idx}] must have 3 tokens (<regex> <target> <action>): {cleaned!r}"
            )
            continue
        pattern, replacement, action = tokens
        if pattern in seen_patterns:
            report.errors.append(f"Duplicate url-rewrite regex at index {idx}: {pattern!r}")
        seen_patterns.add(pattern)

        action_lower = action.lower()
        if action_lower not in KNOWN_REWRITE_ACTIONS:
            report.errors.append(
                f"http.url-rewrite[{idx}] uses unknown Stash action {action!r}"
            )
        elif replacement == "-" and action_lower not in KNOWN_REJECT_ACTIONS:
            report.errors.append(
                f"http.url-rewrite[{idx}] uses '-' target with non-reject action {action!r}"
            )

        _check_regex_and_mitm(
            label=f"http.url-rewrite[{idx}]",
            pattern=pattern,
            mitm_hosts=mitm_hosts,
            rejected_domains=rejected_domains,
            used_mitm=used_mitm,
            report=report,
        )


def _validate_scripts(
    scripts: Any,
    providers: Any,
    mitm_hosts: list[str],
    rejected_domains: set[str],
    used_mitm: set[str],
    report: ValidationReport,
) -> None:
    if not isinstance(providers, dict):
        report.errors.append("Top-level 'script-providers' must be a mapping")
        providers = {}
    else:
        report.script_providers_count = len(providers)
        for prov_name, prov_cfg in providers.items():
            if not isinstance(prov_cfg, dict) or not isinstance(prov_cfg.get("url"), str):
                report.errors.append(f"script-providers.{prov_name} must define a string 'url'")
            elif not prov_cfg["url"].startswith(("http://", "https://")):
                report.errors.append(
                    f"script-providers.{prov_name}.url must start with http:// or https://"
                )

    if not isinstance(scripts, list):
        report.errors.append("'http.script' must be a list")
        return

    report.scripts_count = len(scripts)
    seen_matches: set[str] = set()
    used_providers: set[str] = set()

    for idx, item in enumerate(scripts, start=1):
        if not isinstance(item, dict):
            report.errors.append(f"http.script[{idx}] must be a mapping")
            continue
        name = item.get("name")
        match_pat = item.get("match")
        script_type = item.get("type")
        if not isinstance(name, str) or not name.strip():
            report.errors.append(f"http.script[{idx}] missing valid 'name'")
        elif name not in providers:
            report.errors.append(f"http.script[{idx}] references missing script-provider {name!r}")
        else:
            used_providers.add(name)

        if not isinstance(script_type, str) or script_type not in KNOWN_SCRIPT_TYPES:
            report.errors.append(
                f"http.script[{idx}] has invalid 'type' {script_type!r} (expected request/response)"
            )
        if "require-body" in item and not isinstance(item["require-body"], bool):
            report.errors.append(f"http.script[{idx}].require-body must be boolean")

        if not isinstance(match_pat, str) or not match_pat.strip():
            report.errors.append(f"http.script[{idx}] missing valid 'match'")
            continue
        if match_pat in seen_matches:
            report.errors.append(f"Duplicate http.script match at index {idx}: {match_pat!r}")
        seen_matches.add(match_pat)

        _check_regex_and_mitm(
            label=f"http.script[{idx}] ({name})",
            pattern=match_pat,
            mitm_hosts=mitm_hosts,
            rejected_domains=rejected_domains,
            used_mitm=used_mitm,
            report=report,
        )

    for prov_name in providers:
        if prov_name not in used_providers:
            report.warnings.append(f"Unused script-provider: {prov_name!r}")


def _check_regex_and_mitm(
    *,
    label: str,
    pattern: str,
    mitm_hosts: list[str],
    rejected_domains: set[str],
    used_mitm: set[str],
    report: ValidationReport,
) -> None:
    try:
        re.compile(pattern)
    except re.error as exc:
        report.errors.append(f"{label} has invalid regex {pattern!r}: {exc}")
        return

    extracted = extract_https_host_patterns(pattern)
    if not extracted.is_https:
        return
    if not extracted.host_patterns:
        report.warnings.append(f"{label} could not extract HTTPS host from regex {pattern!r}")
        return

    for host_pat in extracted.host_patterns:
        matched_any = False
        for raw_mitm in mitm_hosts:
            if raw_mitm.startswith("-"):
                continue
            mitm_host = strip_mitm_port(raw_mitm)
            if fnmatch.fnmatchcase(host_pat, mitm_host):
                matched_any = True
                used_mitm.add(raw_mitm.lower())
        if not matched_any:
            report.errors.append(
                f"{label} targets HTTPS host {host_pat!r} which is not covered by http.mitm"
            )
        if extracted.has_non_443_port:
            has_port_mitm = any(
                ":" in m and fnmatch.fnmatchcase(host_pat, strip_mitm_port(m))
                for m in mitm_hosts
                if not m.startswith("-")
            )
            if not has_port_mitm:
                report.warnings.append(
                    f"{label} matches explicit non-443 port on {host_pat!r}, "
                    f"but http.mitm does not specify a port wildcard (e.g. {host_pat}:*)"
                )
        if host_pat in rejected_domains:
            report.warnings.append(
                f"{label} targets host {host_pat!r} which is already DOMAIN-REJECTed in rules"
            )


def validate_override(path: Path) -> ValidationReport:
    """Run all static checks on an override file and return a ValidationReport."""
    report = ValidationReport()
    if not path.is_file():
        report.errors.append(f"Override file not found: {path}")
        return report

    text = path.read_text(encoding="utf-8")
    _validate_tabs(text, report)

    try:
        data = load_yaml_strict(text)
    except yaml.YAMLError as exc:
        report.errors.append(f"YAML parse error: {exc}")
        return report

    if not isinstance(data, dict):
        report.errors.append("Root YAML document must be a mapping")
        return report

    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        report.errors.append("Top-level 'version' must be a non-empty string")
    else:
        report.version = version.strip()

    if not isinstance(data.get("name"), str) or not data["name"].strip():
        report.errors.append("Top-level 'name' must be a non-empty string")

    rejected_domains = _validate_rules(data.get("rules"), report)

    http = data.get("http")
    if not isinstance(http, dict):
        report.errors.append("Top-level 'http' must be a mapping")
        return report

    mitm_hosts = _validate_mitm(http.get("mitm"), report)
    used_mitm: set[str] = set()
    _validate_url_rewrites(
        http.get("url-rewrite"),
        mitm_hosts,
        rejected_domains,
        used_mitm,
        report,
    )
    _validate_scripts(
        http.get("script"),
        data.get("script-providers"),
        mitm_hosts,
        rejected_domains,
        used_mitm,
        report,
    )

    for raw_mitm in mitm_hosts:
        if raw_mitm.startswith("-"):
            continue
        if raw_mitm.lower() not in used_mitm:
            report.errors.append(f"Unused MITM hostname (no matching rewrite or script): {raw_mitm!r}")

    return report


def print_report(report: ValidationReport) -> None:
    """Print validation summary, warnings, and errors to stdout."""
    print(f"Version: {report.version}")
    print(f"Domain rules count: {report.domain_rules_count}")
    print(f"MITM hosts count: {report.mitm_hosts_count}")
    print(f"URL rewrites count: {report.url_rewrites_count}")
    print(f"Scripts count: {report.scripts_count}")
    print(f"Script providers count: {report.script_providers_count}")

    if report.warnings:
        print("\nWarnings:")
        for warn in report.warnings:
            print(f"  - [WARN] {warn}")

    if report.errors:
        print("\nErrors:")
        for err in report.errors:
            print(f"  - [ERROR] {err}")
        print(f"\nValidation FAILED ({len(report.errors)} error(s))")
    else:
        print("\nValidation PASSED")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Stash Extra-AdBlock.stoverride")
    parser.add_argument(
        "file",
        nargs="?",
        default=str(DEFAULT_OVERRIDE),
        help="Path to .stoverride file (default: Extra-AdBlock.stoverride)",
    )
    args = parser.parse_args(argv)
    report = validate_override(Path(args.file))
    print_report(report)
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
