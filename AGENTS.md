# AGENTS.md

## Scope & Permanent Contract

- Repository: `wiwiwiwiwii/Ad-blocker`, default branch: `main`.
- Do not modify any unrelated repository, especially `dwss-official-account`.
- Single published override: `Extra-AdBlock.stoverride`. Never split it into multiple `.stoverride` files and never create per-app `.stoverride` files.
- **Permanent URL contract**: never rename `Extra-AdBlock.stoverride` for version releases. Record `version` and `date` only inside the file so both public URLs remain stable:
  - Raw URL: `https://raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride`
  - Stash install URL: `https://link.stash.ws/install-override/raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride`
- Never force-push `main`. Never commit secrets or local Stash API credentials (`.env.local` is gitignored).

## Repository Layout

- `Extra-AdBlock.stoverride` — sole Stash override subscribed by iOS/iPadOS devices
- `installed-stack.yaml` — deployed 3-layer stack and disabled/deprecated modules (single source of truth for upstream URLs)
- `sources.yaml` — upstream repositories, priority tiers, and ingestion policy
- `requirements-dev.txt` — local Python validation dependencies (never add runtime dependencies to the override)
- `tools/validate.py` — static YAML, Stash schema, regex, dedup, and MITM coverage validator
- `tools/audit_upstreams.py` — live diff against Shiina Lite & Startup Ads plus SHA256 tracking of remote script providers; writes `reports/upstream-audit.md`
- `tools/release_check.py` — release gate running `validate.py` -> `audit_upstreams.py` -> risk scan; prints `PASS` or `REVIEW REQUIRED`
- `reports/.gitkeep` — holds generated local audit reports (`reports/upstream-audit.md` is gitignored)

## Deployed 3-Layer Stack

Fixed architecture (details in `installed-stack.yaml`):

1. **Shiina AdBlock Lite** — continuously updated public base (`Bilibili`, `Cainiao`, `Tieba`, `Zhihu`, `Taobao`, `JD`, `Pinduoduo`, `Xianyu`, `Xiaohongshu`, `SMZDM`, `Ctrip`, plus generic ad domains).
2. **Shiina Startup Ads** — generic splash-ad supplement. Already handles `startup.umetrip.com` and `discardrp.umetrip.com`; do not duplicate Umetrip basic startup/discard handling in Extra (narrow `home / umerp / bkclient` native-response filtering in Extra is allowed because Startup Ads does not provide it).
3. **`Extra-AdBlock.stoverride`** — narrow supplement for the user's actually installed apps.

Do not re-enable:
- Blackmatrix7 `AdvertisingLite`, `AllInOne`, or legacy `开屏去广告`
- Standalone Taobao or JD overrides duplicated by Shiina Lite
- Standalone China Mobile override duplicated by Extra
- Shiina Core DNS unless explicitly approved by the user

Design rule: keep Extra narrow and explainable; never turn it into a multi-thousand-rule generic ad list.

## Upstream Sources

Priority order is defined in `sources.yaml`:

- **Priority 1**: `ShiinaWong/stash-configs` (primary Stash-native base), `qsoyq/stash` (narrow Stash-native overrides).
- **Priority 2**: `ifflagged/Romeo` (Kelee mirror), `zirawell/R-Store`, `fmz200/wool_scripts` (app-specific endpoints and scripts). Never copy Kelee or R-Store modules wholesale; cherry-pick only narrow, low-risk ad/marketing rules and convert to Stash syntax.
- **Priority 3**: `blackmatrix7/ios_rule_script` (historical cross-check only; never resurrect stale endpoints without current upstream or live-traffic confirmation).

## Rule Admission Policy

Add a rule to `Extra-AdBlock.stoverride` only when all of the following hold:
1. The app is installed or explicitly requested by the user.
2. The endpoint is confirmed by a maintained upstream or live Stash traffic capture.
3. Neither Shiina Lite nor Shiina Startup Ads already handles it adequately.
4. The endpoint is narrow enough that its effect and risk are clear.
5. It targets ad or marketing content without obvious risk to login, payment, booking, navigation, messaging, or order management.

If uncertain -> omit the rule and report it for manual review.

### Allowed by Default

- Splash ads, feed ads, promotional banners, marketing popups, floating promo widgets, ad cards
- Search ads, marketing search words, hot-search promotions, activity promotions, coupon marketing popups, red-dot marketing prompts
- Dedicated ad SDKs and ad domains
- Low-risk Kelee-style cleanup when side effects are not obvious: search hot words, promotional recommendations, commerce activity popups, ad-like related recommendations

### Review Carefully Before Adding

- Homepage modules, "My" page modules, navigation tabs, order pages, membership pages, wallet modules, core business entry points, general recommendation feeds

### Explicitly Forbidden (Never Auto-Add or Auto-Release)

- VIP / membership spoofing, fake levels or expiration dates, unlocking paid features
- Payment, checkout, entitlement, or order-state modification
- Login bypasses, security check removal, certificate pinning or anti-fraud bypasses
- Account identity or follow-relationship modification
- Watermark removal or download-restriction bypass as the primary purpose
- Broad deletion of core navigation tabs or aggressive homepage whitelisting
- HTTPS MITM on banking, payment, brokerage, government, identity, or medical apps (e.g., ICBC, Bank of China, CMB, HSBC, UnionPay, PayPal, IBKR, OKX, tax/medical-insurance/government/immigration apps). A narrow non-MITM domain reject for a dedicated ad host requires explicit review.

Previously rejected patterns (do not re-introduce):
- Kelee NetEase Cloud Music VIP/account-state edits
- Aggressive Didi homepage/navigation whitelisting
- Aggressive Amap "My" page / POI structural deletion
- Broad China Mobile `aggregationData` blocking that breaks login/tool UI
- Kelee Xiaohongshu watermark/download rules
- Large Pinduoduo UI/order rewrites or JD personal-center removals

## Intended App Coverage

- **Finance / News**: Jin10, Eastmoney, Tonghuashun, Xueqiu, CLS, WallstreetCN, Jiemian, Tiantian Fund
- **Travel / Transport**: Umetrip, Railway 12306, Traffic Management 12123, Meituan, Dianping, Amap, Didi, China Southern, China Eastern, Huazhu, Hilton China, Atour
- **Carriers**: China Mobile, China Unicom
- **Social / Comics**: Weibo, Bilibili Comics
- **Music / Reading / Utilities**: Ximalaya, NetEase Cloud Music, QQ Music, iReader, Mail Master, Baidu Netdisk, Fitdays, Mi Home
- **Jobs / Shopping**: Liepin, Sam's Club
- **Narrow supplements for Shiina-covered apps**: JD, Pinduoduo, Xianyu, Xiaohongshu (search/promo endpoints lacking in Shiina Lite only)

## Standard Maintenance Workflow ("XX App 还有广告")

1. Check whether `Extra-AdBlock.stoverride` already handles the app.
2. Check whether Shiina Lite or Shiina Startup Ads recently added coverage.
3. Search `Kelee/Romeo`, `R-Store`, `fmz200/wool_scripts`, and `qsoyq/stash`.
4. Inspect live Stash HTTP traffic capture (via Stash MCP if configured) when upstream rules are missing or stale.
5. Identify the narrowest ad endpoint and assess side-effect risk against the admission policy.
6. Edit `Extra-AdBlock.stoverride` (never create a new `.stoverride` file).
7. If rule behavior changed -> bump `version` and update `date` (keep `name` unchanged). If no rule behavior changed -> do not bump `version`.
8. Run `python tools/release_check.py` (which executes `validate.py`, `audit_upstreams.py`, and risk scanning).
9. If output is `REVIEW REQUIRED` -> stop, do not push, and report every flagged item for user decision.
10. Only when `PASS` (or after explicit user approval of review items) -> commit with a clear message naming the changed apps, and push to `origin main`.
11. Verify the GitHub Raw URL returns HTTP 200 with the expected `version` and content.
12. Refresh remote resources in Stash and run a runtime smoke test.

## Release Gate & Automated Tools

Install dev dependency once: `pip install -r requirements-dev.txt`.

- `python tools/validate.py` — fails (non-zero exit) on YAML parse errors, tab indentation, duplicate YAML keys, invalid Stash sections/types, duplicate MITM/rules/rewrites/script matches, unknown URL rewrite actions, regex syntax errors, missing `script-providers`, HTTPS endpoints uncovered by `http.mitm`, or unused `http.mitm` hosts. Never mutates files.
- `python tools/audit_upstreams.py` — fetches live Shiina Lite and Shiina Startup Ads, reports exact/host overlaps and `startup.umetrip.com` / `discardrp.umetrip.com` duplication, downloads every remote `script-provider`, computes SHA256, compares against the prior `reports/upstream-audit.md`, and writes an updated `reports/upstream-audit.md` categorizing `SAFE_DUPLICATE`, `REVIEW_REQUIRED`, `SCRIPT_CHANGED`, and `SOURCE_UNAVAILABLE`. Never auto-accepts upstream changes.
- `python tools/release_check.py` — sequentially runs `validate.py`, `audit_upstreams.py`, and risk scanning for sensitive keywords (`login`, `auth`, `token`, `pay`, `payment`, `checkout`, `security`, `verify`, `certificate`, `pin`, `wallet`, `member`, `vip`, `entitlement`, `subscription`, `order`) plus sensitive-app MITM hosts. Prints `PASS` (exit 0) or `REVIEW REQUIRED` (exit non-zero). Never auto-push on `REVIEW REQUIRED`.

## Git Workflow

Standard flow:

```bash
git pull --ff-only
# edit files
python tools/release_check.py
# only after PASS (or explicit user approval):
git add Extra-AdBlock.stoverride ...
git commit -m "Update <App>: <concise change>"
git push origin main
```

- Always verify the target repository is `wiwiwiwiwii/Ad-blocker` on branch `main`.
- Never commit `.env.local` or secrets.
- Every rule behavior change must bump `version` and update `date`.

## Stash MCP Optional Integration

GitHub `main` is always the source of truth. Never make permanent rule edits only inside Stash MCP without writing them back to Git.

If Stash 5.1+ MCP Server is enabled (`Settings -> External Access -> Allow External Control -> Enable MCP Server`) and configured locally (secrets in `.env.local` or the agent's secret store):
- After static `release_check.py` passes and changes are pushed to `main`, use Stash MCP to inspect active overrides, trigger remote resource updates, capture HTTP traffic, verify rule matches, test rewrites/scripts, inspect script logs, and check DNS/connection health.
- If a runtime test fails, fix the rule in Git, re-run `release_check.py`, push again, and re-test.
- If Stash MCP is not configured, run the manual smoke-test checklist on device (spot-check changed apps plus core login/booking/navigation/order/playback flows; disable Extra alone first if anything breaks).

## Required Maintenance Report Format

After every maintenance run, reply using this exact structure:

```text
Version:
Apps changed:
Rules added:
Rules removed:
MITM hosts:
Validation:
Upstream audit:
Runtime test:
Commit:
Raw URL:
Stash install URL:
```
