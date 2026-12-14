#!/usr/bin/env python3
"""Upstream overlap and remote script-provider auditor for Extra-AdBlock.stoverride.

Fetches latest Shiina AdBlock Lite and Shiina Startup Ads, compares overlaps with
Extra-AdBlock.stoverride, checks Umetrip startup/discard duplication, downloads and
hashes all referenced remote script-providers, and writes reports/upstream-audit.md.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import fnmatch
import hashlib
from pathlib import Path
import re
import sys
from typing import Any
import urllib.error
import urllib.request

import yaml

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from validate import (  # noqa: E402
    extract_https_host_patterns,
    load_yaml_strict,
    strip_mitm_port,
)

DEFAULT_OVERRIDE = REPO_ROOT / "Extra-AdBlock.stoverride"
DEFAULT_STACK = REPO_ROOT / "installed-stack.yaml"
DEFAULT_REPORT = REPO_ROOT / "reports" / "upstream-audit.md"

HTTP_TIMEOUT_SECONDS = 25
USER_AGENT = "Ad-blocker-upstream-audit/1.0"
UMETRIP_SHIIINA_MANAGED = ("startup.umetrip.com", "discardrp.umetrip.com")
PREV_HASH_ROW_RE = re.compile(
    r"^\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*[^|]+\|\s*`([0-9a-f]{64})`\s*\|",
    re.MULTILINE,
)


@dataclass(frozen=True)
class AuditItem:
    """Single categorized finding in the upstream audit."""

    category: str  # SAFE_DUPLICATE | REVIEW_REQUIRED | SCRIPT_CHANGED | SOURCE_UNAVAILABLE
    source: str
    detail: str


@dataclass(frozen=True)
class ScriptProviderResult:
    """Download and hash comparison result for one remote script provider."""

    name: str
    url: str
    http_status: str
    sha256: str
    previous_sha256: str
    status: str  # UNCHANGED | BASELINE | SCRIPT_CHANGED | SOURCE_UNAVAILABLE
    size_bytes: int


@dataclass
class AuditReport:
    """Full audit data written to reports/upstream-audit.md."""

    generated_at_utc: str
    extra_version: str
    upstream_meta: dict[str, str] = field(default_factory=dict)
    umetrip_check_lines: list[str] = field(default_factory=list)
    script_results: list[ScriptProviderResult] = field(default_factory=list)
    items: list[AuditItem] = field(default_factory=list)

    def count(self, category: str) -> int:
        return sum(1 for item in self.items if item.category == category)


def fetch_url(url: str, timeout_seconds: int = HTTP_TIMEOUT_SECONDS) -> tuple[int, bytes]:
    """Fetch a remote URL with an explicit timeout and return (status_code, body_bytes)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        status = getattr(resp, "status", 200)
        return int(status), resp.read()


def load_previous_script_hashes(report_path: Path) -> dict[str, str]:
    """Parse provider -> SHA256 hashes from the previous reports/upstream-audit.md."""
    if not report_path.is_file():
        return {}
    text = report_path.read_text(encoding="utf-8", errors="replace")
    hashes: dict[str, str] = {}
    for match in PREV_HASH_ROW_RE.finditer(text):
        provider_name, _url, sha256_hex = match.groups()
        hashes[provider_name] = sha256_hex.lower()
    return hashes


def load_upstream_urls(stack_path: Path) -> dict[str, str]:
    """Read Shiina Lite and Shiina Startup Ads raw URLs from installed-stack.yaml."""
    data = yaml.safe_load(stack_path.read_text(encoding="utf-8"))
    urls: dict[str, str] = {}
    for item in data.get("enabled_remote_overrides", []):
        name = str(item.get("name", "")).strip()
        raw_url = str(item.get("raw_url", "")).strip()
        if name in {"Shiina AdBlock Lite", "Shiina Startup Ads"} and raw_url:
            urls[name] = raw_url
    return urls


def _normalize_rule(rule: str) -> tuple[str, str, str]:
    parts = [p.strip() for p in rule.split(",")]
    rtype = parts[0].upper() if parts else ""
    value = parts[1].lower() if len(parts) > 1 else ""
    policy = parts[2].upper() if len(parts) > 2 else ""
    return rtype, value, policy


def _normalize_rewrite(entry: str) -> tuple[str, str]:
    tokens = entry.strip().split()
    if len(tokens) >= 3:
        return tokens[0], tokens[-1].lower()
    return entry.strip(), ""


def _collect_hosts_from_override(data: dict[str, Any]) -> set[str]:
    hosts: set[str] = set()
    http = data.get("http") or {}
    for h in http.get("mitm") or []:
        if isinstance(h, str) and not h.startswith("-"):
            hosts.add(strip_mitm_port(h))
    for rw in http.get("url-rewrite") or []:
        if isinstance(rw, str):
            pat, _ = _normalize_rewrite(rw)
            hosts.update(extract_https_host_patterns(pat).host_patterns)
    for sc in http.get("script") or []:
        if isinstance(sc, dict) and isinstance(sc.get("match"), str):
            hosts.update(extract_https_host_patterns(sc["match"]).host_patterns)
    return hosts


def _compare_domain_rules(
    extra_data: dict[str, Any],
    up_name: str,
    up_data: dict[str, Any],
    report: AuditReport,
) -> None:
    up_rules = [r for r in (up_data.get("rules") or []) if isinstance(r, str)]
    up_exact = {_normalize_rule(r): r for r in up_rules}
    up_suffixes = {
        val
        for rtype, val, policy in up_exact
        if rtype == "DOMAIN-SUFFIX" and policy.startswith("REJECT")
    }

    for rule in extra_data.get("rules") or []:
        if not isinstance(rule, str):
            continue
        norm = _normalize_rule(rule)
        if norm in up_exact:
            report.items.append(
                AuditItem(
                    category="SAFE_DUPLICATE",
                    source=up_name,
                    detail=f"Exact duplicate domain rule: `{rule}`",
                )
            )
            continue
        rtype, val, policy = norm
        if rtype in {"DOMAIN", "DOMAIN-SUFFIX"} and policy.startswith("REJECT"):
            for suffix in up_suffixes:
                if val == suffix or val.endswith("." + suffix):
                    report.items.append(
                        AuditItem(
                            category="REVIEW_REQUIRED",
                            source=up_name,
                            detail=(
                                f"Extra rule `{rule}` is already covered by "
                                f"{up_name} `DOMAIN-SUFFIX,{suffix},REJECT`"
                            ),
                        )
                    )
                    break


def _compare_rewrites_and_scripts(
    extra_data: dict[str, Any],
    up_name: str,
    up_data: dict[str, Any],
    report: AuditReport,
) -> None:
    ex_http = extra_data.get("http") or {}
    up_http = up_data.get("http") or {}

    up_rewrites_raw = [r.strip() for r in (up_http.get("url-rewrite") or []) if isinstance(r, str)]
    up_rewrites_by_pat = {_normalize_rewrite(r)[0]: r for r in up_rewrites_raw}
    up_rewrite_hosts: set[str] = set()
    for rw in up_rewrites_raw:
        up_rewrite_hosts.update(extract_https_host_patterns(_normalize_rewrite(rw)[0]).host_patterns)

    for rw in ex_http.get("url-rewrite") or []:
        if not isinstance(rw, str):
            continue
        cleaned = rw.strip()
        pat, _ = _normalize_rewrite(cleaned)
        if cleaned in up_rewrites_raw or pat in up_rewrites_by_pat:
            report.items.append(
                AuditItem(
                    category="SAFE_DUPLICATE",
                    source=up_name,
                    detail=f"Exact duplicate URL rewrite: `{cleaned}`",
                )
            )

    up_script_matches = {
        sc["match"].strip()
        for sc in (up_http.get("script") or [])
        if isinstance(sc, dict) and isinstance(sc.get("match"), str)
    }
    for sc in ex_http.get("script") or []:
        if not isinstance(sc, dict) or not isinstance(sc.get("match"), str):
            continue
        match_pat = sc["match"].strip()
        if match_pat in up_script_matches:
            report.items.append(
                AuditItem(
                    category="SAFE_DUPLICATE",
                    source=up_name,
                    detail=f"Exact duplicate script match ({sc.get('name')}): `{match_pat}`",
                )
            )

    up_mitm = {
        strip_mitm_port(h)
        for h in (up_http.get("mitm") or [])
        if isinstance(h, str) and not h.startswith("-")
    }
    up_domain_rejects = {
        _normalize_rule(r)[1]
        for r in (up_data.get("rules") or [])
        if isinstance(r, str)
        and _normalize_rule(r)[0] in {"DOMAIN", "DOMAIN-SUFFIX"}
        and _normalize_rule(r)[2].startswith("REJECT")
    }

    for raw_host in ex_http.get("mitm") or []:
        if not isinstance(raw_host, str) or raw_host.startswith("-"):
            continue
        host = strip_mitm_port(raw_host)
        if any(fnmatch.fnmatchcase(host, u) or fnmatch.fnmatchcase(u, host) for u in up_mitm):
            report.items.append(
                AuditItem(
                    category="REVIEW_REQUIRED",
                    source=up_name,
                    detail=(
                        f"Shared MITM host `{raw_host}` also appears in {up_name} "
                        "(acceptable only if Extra adds distinct narrow behavior)"
                    ),
                )
            )
        if host in up_domain_rejects:
            report.items.append(
                AuditItem(
                    category="REVIEW_REQUIRED",
                    source=up_name,
                    detail=(
                        f"Extra MITM host `{raw_host}` is already rejected at DNS/domain level "
                        f"by {up_name}"
                    ),
                )
            )


def _check_umetrip_overlap(
    extra_data: dict[str, Any],
    startup_data: dict[str, Any] | None,
    report: AuditReport,
) -> None:
    extra_hosts = _collect_hosts_from_override(extra_data)
    extra_rule_domains = {
        _normalize_rule(r)[1] for r in (extra_data.get("rules") or []) if isinstance(r, str)
    }
    startup_hosts = _collect_hosts_from_override(startup_data) if startup_data else set()
    startup_rule_domains = (
        {_normalize_rule(r)[1] for r in (startup_data.get("rules") or []) if isinstance(r, str)}
        if startup_data
        else set()
    )

    for target in UMETRIP_SHIIINA_MANAGED:
        in_extra = target in extra_hosts or target in extra_rule_domains
        in_startup = target in startup_hosts or target in startup_rule_domains
        if in_extra:
            report.umetrip_check_lines.append(
                f"- `{target}`: **DUPLICATED IN EXTRA** (Shiina Startup Ads coverage: {in_startup})"
            )
            report.items.append(
                AuditItem(
                    category="SAFE_DUPLICATE",
                    source="Shiina Startup Ads",
                    detail=(
                        f"Umetrip host `{target}` is managed by Shiina Startup Ads "
                        "and must not be duplicated in Extra"
                    ),
                )
            )
        else:
            report.umetrip_check_lines.append(
                f"- `{target}`: OK — not duplicated in Extra "
                f"(present in Shiina Startup Ads: {'yes' if in_startup else 'no'})"
            )


def _audit_script_providers(
    extra_data: dict[str, Any],
    prev_hashes: dict[str, str],
    report: AuditReport,
) -> None:
    providers = extra_data.get("script-providers") or {}
    for name, cfg in providers.items():
        url = str((cfg or {}).get("url", "")).strip()
        prev_sha = prev_hashes.get(name, "")
        try:
            http_status, body = fetch_url(url)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            report.script_results.append(
                ScriptProviderResult(
                    name=name,
                    url=url,
                    http_status=f"ERROR ({exc})",
                    sha256="-",
                    previous_sha256=prev_sha or "-",
                    status="SOURCE_UNAVAILABLE",
                    size_bytes=0,
                )
            )
            report.items.append(
                AuditItem(
                    category="SOURCE_UNAVAILABLE",
                    source=name,
                    detail=f"Remote script provider `{name}` unreachable ({url}): {exc}",
                )
            )
            continue

        sha256_hex = hashlib.sha256(body).hexdigest()
        if not prev_sha:
            status = "BASELINE"
        elif sha256_hex != prev_sha:
            status = "SCRIPT_CHANGED"
            report.items.append(
                AuditItem(
                    category="SCRIPT_CHANGED",
                    source=name,
                    detail=(
                        f"Remote script `{name}` SHA256 changed from `{prev_sha[:12]}...` "
                        f"to `{sha256_hex[:12]}...` ({url})"
                    ),
                )
            )
        else:
            status = "UNCHANGED"

        report.script_results.append(
            ScriptProviderResult(
                name=name,
                url=url,
                http_status=str(http_status),
                sha256=sha256_hex,
                previous_sha256=prev_sha or "-",
                status=status,
                size_bytes=len(body),
            )
        )


def render_markdown_report(report: AuditReport) -> str:
    """Format AuditReport into Markdown for reports/upstream-audit.md."""
    lines = [
        "# Upstream Audit Report",
        "",
        f"- Generated (UTC): `{report.generated_at_utc}`",
        f"- Extra version: `{report.extra_version}`",
    ]
    for up_name, meta in report.upstream_meta.items():
        lines.append(f"- {up_name}: {meta}")

    lines.extend(
        [
            "",
            "## Summary",
            "",
            "| Category | Count |",
            "| --- | ---: |",
            f"| `SAFE_DUPLICATE` | {report.count('SAFE_DUPLICATE')} |",
            f"| `REVIEW_REQUIRED` | {report.count('REVIEW_REQUIRED')} |",
            f"| `SCRIPT_CHANGED` | {report.count('SCRIPT_CHANGED')} |",
            f"| `SOURCE_UNAVAILABLE` | {report.count('SOURCE_UNAVAILABLE')} |",
            "",
            "## Umetrip Special Check",
            "",
            *report.umetrip_check_lines,
            "",
            "## Remote Script Providers",
            "",
            "| Provider | URL | HTTP | SHA256 | Previous SHA256 | Size (bytes) | Status |",
            "| --- | --- | --- | --- | --- | ---: | --- |",
        ]
    )

    for sc in report.script_results:
        prev_display = f"`{sc.previous_sha256}`" if sc.previous_sha256 != "-" else "-"
        sha_display = f"`{sc.sha256}`" if sc.sha256 != "-" else "-"
        lines.append(
            f"| `{sc.name}` | `{sc.url}` | {sc.http_status} | "
            f"{sha_display} | {prev_display} | {sc.size_bytes} | `{sc.status}` |"
        )

    for category in ("SAFE_DUPLICATE", "REVIEW_REQUIRED", "SCRIPT_CHANGED", "SOURCE_UNAVAILABLE"):
        lines.extend(["", f"## {category}", ""])
        cat_items = [item for item in report.items if item.category == category]
        if not cat_items:
            lines.append("- None")
        else:
            for item in cat_items:
                lines.append(f"- [{item.source}] {item.detail}")

    lines.append("")
    return "\n".join(lines)


def run_audit(
    override_path: Path = DEFAULT_OVERRIDE,
    stack_path: Path = DEFAULT_STACK,
    report_path: Path = DEFAULT_REPORT,
) -> AuditReport:
    """Execute upstream comparison and remote script SHA256 tracking."""
    extra_data = load_yaml_strict(override_path.read_text(encoding="utf-8"))
    prev_hashes = load_previous_script_hashes(report_path)
    upstream_urls = load_upstream_urls(stack_path)

    report = AuditReport(
        generated_at_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        extra_version=str(extra_data.get("version", "<missing>")),
    )

    fetched_upstreams: dict[str, dict[str, Any]] = {}
    for up_name, url in upstream_urls.items():
        try:
            status, body = fetch_url(url)
            parsed = yaml.safe_load(body.decode("utf-8", errors="replace"))
            if not isinstance(parsed, dict):
                raise ValueError("Upstream YAML root is not a mapping")
            fetched_upstreams[up_name] = parsed
            up_sha = hashlib.sha256(body).hexdigest()[:12]
            report.upstream_meta[up_name] = (
                f"HTTP {status}, sha256 `{up_sha}...`, "
                f"rules={len(parsed.get('rules') or [])}, "
                f"mitm={len((parsed.get('http') or {}).get('mitm') or [])}, "
                f"rewrites={len((parsed.get('http') or {}).get('url-rewrite') or [])}, "
                f"scripts={len((parsed.get('http') or {}).get('script') or [])}"
            )
        except (urllib.error.URLError, TimeoutError, OSError, yaml.YAMLError, ValueError) as exc:
            report.upstream_meta[up_name] = f"UNAVAILABLE ({exc})"
            report.items.append(
                AuditItem(
                    category="SOURCE_UNAVAILABLE",
                    source=up_name,
                    detail=f"Failed to fetch or parse {up_name} ({url}): {exc}",
                )
            )

    for up_name, up_data in fetched_upstreams.items():
        _compare_domain_rules(extra_data, up_name, up_data, report)
        _compare_rewrites_and_scripts(extra_data, up_name, up_data, report)

    _check_umetrip_overlap(extra_data, fetched_upstreams.get("Shiina Startup Ads"), report)
    _audit_script_providers(extra_data, prev_hashes, report)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_markdown_report(report), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit upstreams and remote scripts")
    parser.add_argument("--override", default=str(DEFAULT_OVERRIDE))
    parser.add_argument("--stack", default=str(DEFAULT_STACK))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args(argv)

    report = run_audit(
        override_path=Path(args.override),
        stack_path=Path(args.stack),
        report_path=Path(args.report),
    )

    print(f"Audit report written to: {args.report}")
    print(f"SAFE_DUPLICATE: {report.count('SAFE_DUPLICATE')}")
    print(f"REVIEW_REQUIRED: {report.count('REVIEW_REQUIRED')}")
    print(f"SCRIPT_CHANGED: {report.count('SCRIPT_CHANGED')}")
    print(f"SOURCE_UNAVAILABLE: {report.count('SOURCE_UNAVAILABLE')}")
    for sc in report.script_results:
        print(f"Script {sc.name}: HTTP {sc.http_status}, SHA256={sc.sha256}, status={sc.status}")

    return 2 if report.count("SOURCE_UNAVAILABLE") > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
