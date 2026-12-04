"""Build data/nahj_makarem_ids.json: printed-number -> nahj.makarem.ir internal id.

The site has no numeric deep links (ids are DB ids, monotonic per kind but with
gaps), so we crawl the 35 paginated index pages once. Rerun to detect renumbering.
Usage: uv run python scripts/build_nahj_links.py
"""

import datetime
import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "nahj_makarem_ids.json"
BASE = "https://nahj.makarem.ir"
KINDS = {"kh": ("speech", 11), "lt": ("letter", 4), "hk": ("wisdom", 20)}
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
# Anchor text is a printed-number hint, but the site's index mislabels some rows,
# so gaps/anomalies are reported instead of aborting the whole table.
LINK = re.compile(r'href="/(speech|letter|wisdom)/(\d+)"[^>]*>\s*(خطبه|نامه|حکمت)\s*([0-9۰-۹]+)')


def main() -> int:
    table: dict[str, dict[str, int]] = {}
    all_gaps: dict[str, list[int]] = {}
    client = httpx.Client(timeout=30, follow_redirects=True, trust_env=False)
    for kind, (route, pages) in KINDS.items():
        found: dict[str, int] = {}
        for page in range(1, pages + 1):
            url = f"{BASE}/{route}" if page == 1 else f"{BASE}/{route}/page/{page}"
            resp = client.get(url)
            resp.raise_for_status()
            for m in LINK.finditer(resp.text):
                num = int(m.group(4).translate(_DIGITS))
                site_id = int(m.group(2))
                if num not in found or site_id < found[num]:
                    found[num] = site_id
            print(f"{route} page {page}/{pages}: total {len(found)}")
        if not found:
            raise SystemExit(f"no links extracted for {kind} — site layout changed?")
        expected = {"kh": 241, "lt": 79, "hk": 480}[kind]
        gaps = [n for n in range(1, expected + 1) if n not in found]
        if len(found) < expected * 0.95:
            raise SystemExit(f"{kind}: only {len(found)}/{expected} extracted — layout changed?")
        if gaps:
            print(f"{kind}: no page found for numbers {gaps} (fallback links)")
        table[kind] = {str(k): found[k] for k in sorted(found)}
        all_gaps[kind] = gaps
    payload = {
        "generated_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "base": BASE,
        "routes": {"kh": "speech", "lt": "letter", "hk": "wisdom", "mq": "speech", "eq": "wisdom"},
        "gaps": all_gaps,
        "kinds": table,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT}: " + ", ".join(f"{k}={len(v)}" for k, v in table.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
