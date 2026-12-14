#!/usr/bin/env python3
"""Release gate for Extra-AdBlock.stoverride.

Sequentially runs:
1. tools/validate.py
2. tools/audit_upstreams.py
3. Risk keyword & sensitive-app MITM scan

Outputs either PASS (exit 0) or REVIEW REQUIRED (exit 1).
Never auto-pushes or mutates repository files.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from validate import load_yaml_strict  # noqa: E402

DEFAULT_OVERRIDE = REPO_ROOT / "Extra-AdBlock.stoverride"
DEFAULT_AUDIT_REPORT = REPO_ROOT / "reports" / "upstream-audit.md"

# Keyword patterns covering all required manual-review risk terms.
# Token-aware regexes avoid obvious unrelated words (e.g. "pinduoduo"/"liepin" for "pin")
# while catching compound API identifiers such as "wscnvip", "loginCheck", "orderList".
RISK_KEYWORD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("login", re.compile(r"login", re.IGNORECASE)),
    ("auth", re.compile(r"auth", re.IGNORECASE)),
    ("token", re.compile(r"token", re.IGNORECASE)),
    ("payment", re.compile(r"payment", re.IGNORECASE)),
    ("pay", re.compile(r"(?<![a-z])pay|pay(?=[A-Z0-9_./-]|$)", re.IGNORECASE)),
    ("checkout", re.compile(r"checkout", re.IGNORECASE)),
    ("security", re.compile(r"security", re.IGNORECASE)),
    ("verify", re.compile(r"verify", re.IGNORECASE)),
    ("certificate", re.compile(r"certificate|cert[-_]?pin", re.IGNORECASE)),
    ("pin", re.compile(r"pinning|ssl[-_]?pin|cert[-_]?pin|(?<![a-z])pin(?![a-z])", re.IGNORECASE)),
    ("wallet", re.compile(r"wallet", re.IGNORECASE)),
    ("member", re.compile(r"member", re.IGNORECASE)),
    ("vip", re.compile(r"vip", re.IGNORECASE)),
    ("entitlement", re.compile(r"entitlement", re.IGNORECASE)),
    ("subscription", re.compile(r"subscription", re.IGNORECASE)),
    ("order", re.compile(r"(?<![a-z])order|order(?=[A-Z0-9_./-]|$)", re.IGNORECASE)),
)

SENSITIVE_MITM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("government", re.compile(r"\.gov(?:\.[a-z]{2})?$", re.IGNORECASE)),
    (
        "banking/payment/brokerage",
        re.compile(
            r"(?:^|\.)(?:icbc|boc|ccb|abcchina|cmbchina|hsbc|unionpay|95516|paypal|ibkr|okx|alipay|tenpay)\.",
            re.IGNORECASE,
        ),
    ),
)

AUDIT_COUNT_RE = re.compile(r"^(SAFE_DUPLICATE|REVIEW_REQUIRED|SCRIPT_CHANGED|SOURCE_UNAVAILABLE):\s*(\d+)$")


@dataclass(frozen=True)
class RiskHit:
    """Single risk-scan match requiring human review."""

    section: str
    keyword: str
    entry: str


def _run_step(cmd: list[str], timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
    )


def scan_risks(override_path: Path) -> list[RiskHit]:
    """Scan active override entries for risk keywords and sensitive-app MITM hosts."""
    data = load_yaml_strict(override_path.read_text(encoding="utf-8"))
    hits: list[RiskHit] = []
    http = data.get("http") or {}

    sections: list[tuple[str, list[str]]] = [
        ("rules", [str(x) for x in (data.get("rules") or [])]),
        ("http.mitm", [str(x) for x in (http.get("mitm") or [])]),
        ("http.url-rewrite", [str(x) for x in (http.get("url-rewrite") or [])]),
        (
            "http.script",
            [
                f"{sc.get('name', '')}: {sc.get('match', '')}"
                for sc in (http.get("script") or [])
                if isinstance(sc, dict)
            ],
        ),
        (
            "script-providers",
            [
                f"{name}: {(cfg or {}).get('url', '')}"
                for name, cfg in (data.get("script-providers") or {}).items()
            ],
        ),
    ]

    for section, entries in sections:
        for entry in entries:
            matched_keywords: set[str] = set()
            for kw, rx in RISK_KEYWORD_PATTERNS:
                if rx.search(entry):
                    if kw == "pay" and "payment" in matched_keywords:
                        continue
                    matched_keywords.add(kw)
                    hits.append(RiskHit(section=section, keyword=kw, entry=entry))

    for host in http.get("mitm") or []:
        host_str = str(host).strip()
        if host_str.startswith("-"):
            continue
        bare_host = host_str.split(":", 1)[0]
        for label, rx in SENSITIVE_MITM_PATTERNS:
            if rx.search(bare_host):
                hits.append(
                    RiskHit(
                        section="http.mitm (sensitive-app)",
                        keyword=label,
                        entry=host_str,
                    )
                )

    return hits


def parse_audit_counts(stdout: str) -> dict[str, int]:
    """Extract summary counts emitted by audit_upstreams.py."""
    counts = {
        "SAFE_DUPLICATE": 0,
        "REVIEW_REQUIRED": 0,
        "SCRIPT_CHANGED": 0,
        "SOURCE_UNAVAILABLE": 0,
    }
    for line in stdout.splitlines():
        match = AUDIT_COUNT_RE.match(line.strip())
        if match:
            counts[match.group(1)] = int(match.group(2))
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run full release check gate")
    parser.add_argument("--override", default=str(DEFAULT_OVERRIDE))
    args = parser.parse_args(argv)
    override_path = Path(args.override)

    review_reasons: list[str] = []

    print("=== [1/3] Running validate.py ===")
    val_res = _run_step(
        [sys.executable, str(TOOLS_DIR / "validate.py"), str(override_path)],
        timeout_seconds=30,
    )
    print(val_res.stdout.rstrip())
    if val_res.stderr.strip():
        print(val_res.stderr.rstrip(), file=sys.stderr)
    if val_res.returncode != 0:
        review_reasons.append(f"validate.py exited with code {val_res.returncode}")

    print("\n=== [2/3] Running audit_upstreams.py ===")
    audit_res = _run_step(
        [sys.executable, str(TOOLS_DIR / "audit_upstreams.py"), "--override", str(override_path)],
        timeout_seconds=120,
    )
    print(audit_res.stdout.rstrip())
    if audit_res.stderr.strip():
        print(audit_res.stderr.rstrip(), file=sys.stderr)
    audit_counts = parse_audit_counts(audit_res.stdout)
    if audit_res.returncode != 0:
        review_reasons.append(f"audit_upstreams.py exited with code {audit_res.returncode}")
    for key in ("SOURCE_UNAVAILABLE", "SCRIPT_CHANGED", "SAFE_DUPLICATE", "REVIEW_REQUIRED"):
        if audit_counts[key] > 0:
            review_reasons.append(
                f"Upstream audit reported {audit_counts[key]} {key} item(s) "
                f"(see {DEFAULT_AUDIT_REPORT.relative_to(REPO_ROOT)})"
            )

    print("\n=== [3/3] Running risk scan ===")
    risk_hits = scan_risks(override_path)
    if risk_hits:
        for hit in risk_hits:
            print(f"  - [RISK:{hit.keyword}] ({hit.section}) {hit.entry}")
        review_reasons.append(f"Risk scan flagged {len(risk_hits)} item(s) for manual review")
    else:
        print("  No risk keyword or sensitive-app MITM hits.")

    print("\n=== Release Gate Verdict ===")
    if review_reasons:
        for reason in review_reasons:
            print(f"  - {reason}")
        print("\nREVIEW REQUIRED")
        return 1

    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
