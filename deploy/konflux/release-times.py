"""Record npm publication times for pnpm's offline minimumReleaseAge check."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import urllib.request

import yaml


RECOVERY = """Review the pins-refresh PR at https://github.com/red-hat-data-services/openclaw-enterprise/pulls?q=is%3Apr+is%3Aopen+head%3Akonflux%2Foce-pins-refresh
Retry on main after the blocker clears (also retried daily):
  gh workflow run konflux-oce-pins-refresh.yml -R red-hat-data-services/openclaw-enterprise --ref main
Or on your own branch, regenerate and commit both inputs together:
  python3 deploy/konflux/release-times.py --write
  git add prefetch-input/oce-controller/{pnpm-lock.yaml,release-times.json}"""


def minimum_age(policy):
    minutes = policy["minimumReleaseAge"]
    if (type(minutes) is not int or minutes < 10080
            or policy.get("minimumReleaseAgeStrict") is not True
            or policy.get("minimumReleaseAgeIgnoreMissingTime") is not False):
        raise ValueError("Controller requires strict minimumReleaseAge of at least seven days")
    return timedelta(minutes=minutes)


def reject_exclusions(policy):
    if policy.get("minimumReleaseAgeExclude"):
        raise ValueError(f"Unapproved minimumReleaseAgeExclude: {policy['minimumReleaseAgeExclude']!r}. "
                         "Remove the exclusion before refreshing the controller.")


def validate_times(name, versions, data, cutoff, age):
    times = {}
    for version, integrity in versions.items():
        if not integrity or data["versions"][version]["dist"]["integrity"] != integrity:
            raise ValueError(f"Registry integrity mismatch for {name}@{version}")
        timestamp = data.get("time", {}).get(version)
        if not timestamp:
            raise ValueError(f"Missing publication time for {name}@{version}")
        published = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if published.tzinfo is None:
            raise ValueError(f"Missing publication timezone for {name}@{version}")
        if published > cutoff:
            eligible = (published + age).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            raise ValueError(f"{name}@{version} published {timestamp}, earliest eligible {eligible}")
        times[version] = timestamp
    return times


def lookup(name, versions, cutoff, age):
    if not re.fullmatch(r"(@[a-z0-9_.-]+/)?[a-z0-9_.-]+", name):
        raise ValueError(name)
    url = "https://registry.npmjs.org/" + name.replace("/", "%2f")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = json.load(response)
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)
    return name, validate_times(name, versions, data, cutoff, age)


def generate(lock, policy):
    now = datetime.now(timezone.utc)
    # Diagnose young versions even when upstream also added an exclusion.
    # No exclusion can authorize generating either file.
    age = minimum_age(policy)
    packages = {}
    for key, entry in yaml.safe_load(lock)["packages"].items():
        name, version = key.rsplit("@", 1)
        packages.setdefault(name, {})[version] = entry["resolution"]["integrity"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        times = dict(pool.map(lambda item: lookup(*item, now - age, age), packages.items()))
    reject_exclusions(policy)
    return json.dumps({"sha256": hashlib.sha256(lock).hexdigest(), "times": times},
                      sort_keys=True, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="refresh both controller inputs")
    mode.add_argument("--check", action="store_true", help="verify both committed inputs")
    mode.add_argument("--check-policy", action="store_true", help="validate workspace policy only")
    args = parser.parse_args()
    target = Path("prefetch-input/oce-controller")
    policy = yaml.safe_load(Path("pnpm-workspace.yaml").read_text())
    try:
        if args.check_policy:
            minimum_age(policy)
            reject_exclusions(policy)
            sys.exit(0)
        lock = Path("pnpm-lock.yaml").read_bytes()
        stale = args.check and (target / "pnpm-lock.yaml").read_bytes() != lock
        if stale:
            print("Root pnpm-lock.yaml differs from the frozen controller copy after a dependency "
                  "change. Checking whether a refresh is eligible.", file=sys.stderr)
        snapshot = generate(lock, policy)
        if args.check:
            if stale or (target / "release-times.json").read_bytes() != snapshot.encode():
                raise ValueError("Frozen controller inputs are stale. Regenerate both files.")
        elif args.write:
            # Finish all registry and policy checks before replacing either input.
            (target / "pnpm-lock.yaml").write_bytes(lock)
            (target / "release-times.json").write_text(snapshot)
        else:
            print(snapshot, end="")
    except (ValueError, KeyError, OSError, yaml.YAMLError) as error:
        sys.exit(f"Controller refresh blocked: {error}\n{RECOVERY}")
