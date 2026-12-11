"""Summarise the API's JSON logs: volume, errors and latency per route.

    docker compose logs --no-log-prefix --since 1h backend | python scripts/log_report.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable


def percentile(values: list[int], share: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def summarise(lines: Iterable[str]) -> dict:
    durations: dict[str, list[int]] = defaultdict(list)
    server_errors: Counter[str] = Counter()
    client_errors: Counter[str] = Counter()
    problems: Counter[str] = Counter()
    for line in lines:
        try:
            entry = json.loads(line)
            level = entry["level"]
        except (ValueError, KeyError, TypeError):
            continue  # not one of our log lines
        if level in ("WARNING", "ERROR", "CRITICAL"):
            problems[f"{level} {entry.get('logger', '?')} {entry.get('error_type', '')}".strip()] += 1
        if "duration_ms" in entry and "route" in entry:
            key = f"{entry.get('method', '?')} {entry['route']}"
            durations[key].append(entry["duration_ms"])
            status = entry.get("status", 0)
            if status >= 500:
                server_errors[key] += 1
            elif status >= 400:
                client_errors[key] += 1
    routes = {
        key: {"requests": len(values), "p50_ms": percentile(values, 0.5), "p95_ms": percentile(values, 0.95),
              "errors_4xx": client_errors[key], "errors_5xx": server_errors[key]}
        for key, values in sorted(durations.items())
    }
    return {"routes": routes, "problems": dict(problems.most_common())}


def main() -> int:
    report = summarise(sys.stdin)
    print(f"{'route':55} {'count':>6} {'p50':>7} {'p95':>7} {'4xx':>5} {'5xx':>5}")
    for key, row in report["routes"].items():
        print(f"{key:55} {row['requests']:6} {row['p50_ms']:7} {row['p95_ms']:7} "
              f"{row['errors_4xx']:5} {row['errors_5xx']:5}")
    print("\nWarnings and errors:" if report["problems"] else "\nNo warnings or errors.")
    for name, count in report["problems"].items():
        print(f"  {count:5}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
