from __future__ import annotations

import argparse
import os
import subprocess
import sys

import httpx


def verify_deployed_endpoints(base_url: str, *, timeout: float = 15.0) -> dict[str, object]:
    """Run read-only smoke checks against deployed health, freshness, sources, and snapshot."""
    clean_base = base_url.rstrip("/")
    with httpx.Client(base_url=clean_base, timeout=timeout) as client:
        health_resp = client.get("/api/health")
        health_resp.raise_for_status()
        health = health_resp.json()
        if health.get("status") != "ok":
            raise RuntimeError(f"Unexpected /api/health payload: {health}")

        freshness_resp = client.get("/api/health/freshness")
        freshness_resp.raise_for_status()
        freshness = freshness_resp.json()
        if not freshness.get("database_ok"):
            raise RuntimeError(f"Database check failed on /api/health/freshness: {freshness}")

        sources_resp = client.get("/api/sources")
        sources_resp.raise_for_status()
        sources = sources_resp.json()
        if not isinstance(sources, list) or len(sources) < 5:
            raise RuntimeError("Expected at least 5 official sources in /api/sources")

        snapshot_resp = client.get("/api/state/snapshot")
        snapshot_resp.raise_for_status()
        snapshot = snapshot_resp.json()
        if "counts" not in snapshot or "approval_actions" not in snapshot:
            raise RuntimeError("Invalid /api/state/snapshot schema")

    return {
        "base_url": clean_base,
        "health": health.get("status"),
        "freshness_status": freshness.get("status"),
        "sources_count": len(sources),
        "snapshot_counts": snapshot.get("counts"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="NexusIQ post-deployment smoke & Section 8 gate")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("NEXUSIQ_BASE_URL", "http://127.0.0.1:8000"),
        help="Deployed backend base URL",
    )
    parser.add_argument(
        "--run-evals",
        action="store_true",
        help="Also execute pytest Section 8 evals against --base-url",
    )
    args = parser.parse_args()

    summary = verify_deployed_endpoints(args.base_url)
    print(f"Smoke OK: {summary}")

    if args.run_evals:
        env = dict(os.environ)
        env["NEXUSIQ_BASE_URL"] = args.base_url.rstrip("/")
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            "backend/pyproject.toml",
            "evals/",
            "-v",
            "--junitxml=evals/report.xml",
        ]
        proc = subprocess.run(cmd, env=env, check=False)
        return proc.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
