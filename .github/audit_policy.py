"""Report unpatched, lower-severity extras without hiding failed audits."""

import json
import re
import subprocess
import sys
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name


def lookup(ghsa):
    return json.loads(subprocess.check_output(["gh", "api", f"/advisories/{ghsa}"]))


def warn_only(name, version, finding):
    ids = {finding["id"], *finding["aliases"]}
    aliases = [key for key in ids if re.fullmatch(r"GHSA-[a-z0-9]{4}(-[a-z0-9]{4}){2}", key)]
    if len(aliases) != 1 or finding["fix_versions"] != []:
        return False

    record = lookup(aliases[0])
    if (
        record["ghsa_id"] != aliases[0]
        or finding["id"] not in (record["ghsa_id"], record["cve_id"])
        or record["type"] != "reviewed"
        or record["withdrawn_at"] is not None
        or record["severity"] not in ("low", "medium")
    ):
        return False
    matches = [
        item
        for item in record["vulnerabilities"]
        if item["package"]["ecosystem"] == "pip"
        and canonicalize_name(item["package"]["name"]) == name
        and item["vulnerable_version_range"]
        and SpecifierSet(item["vulnerable_version_range"]).contains(version, prereleases=True)
    ]
    return bool(matches) and all(item["first_patched_version"] is None for item in matches)


def check(status, dependencies, resolved, required):
    """Return zero only for clean scans and explicitly verified warnings."""
    audited = {
        canonicalize_name(dep["name"], validate=True): dep["version"] for dep in dependencies
    }
    if (
        not required
        or not required.items() <= resolved.items()
        or len(dependencies) != len(audited)
        or audited != resolved
    ):
        print("::error::Incomplete audit or inconsistent dependency versions")
        return 1
    found = False
    blocked = False
    for dep in dependencies:
        name = canonicalize_name(dep["name"], validate=True)
        for finding in dep["vulns"]:
            found = True
            warning = name not in required and warn_only(name, dep["version"], finding)
            level = "warning" if warning else "error"
            detail = " (optional, low or medium severity, no patch available)" if warning else ""
            message = f"{name} {dep['version']} {finding['id']}{detail}"
            message = message.replace("%", "%25").replace("\n", "%0A").replace("\r", "%0D")
            print(f"::{level}::{message}")
            blocked |= not warning
    if status != int(found):
        print("::error::pip-audit exit code does not match the report")
        return 1
    return int(blocked)


def pins(report):
    packages = json.loads(report.read_bytes())["install"]
    return {
        canonicalize_name(p["metadata"]["name"], validate=True): p["metadata"]["version"]
        for p in packages
    }


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    raise SystemExit(
        check(
            int(sys.argv[2]),
            json.loads((directory / "audit.json").read_bytes())["dependencies"],
            pins(directory / "resolved.json"),
            pins(directory / "required.json"),
        )
    )
