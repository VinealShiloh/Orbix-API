"""Fail if a package the image ships has a published security hole.

The image installs requirements.lock, which Dependabot does not update.
Run: python scripts/check_lock.py  (sends package names and versions to osv.dev)
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "requirements.lock"


def packages(text: str) -> list[tuple[str, str]]:
    return re.findall(r"(?m)^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s;]+)", text)


def main() -> int:
    shipped = packages(LOCK.read_text())
    query = {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in shipped]}
    request = urllib.request.Request("https://api.osv.dev/v1/querybatch", json.dumps(query).encode(),
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        results = json.load(response)["results"]
    if not shipped or len(results) != len(shipped):
        print("Could not check every package")
        return 1
    bad = [(n, v, [h["id"] for h in r["vulns"]]) for (n, v), r in zip(shipped, results) if r.get("vulns")]
    for name, version, ids in bad:
        print(f"{name} {version}: {', '.join(ids)}  (see https://osv.dev/vulnerability/{ids[0]})")
    print(f"{len(shipped)} packages checked, {len(bad)} with known security holes")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
