"""Read-only health and retention report for the private Windows pilot.

The report contains service status and aggregate storage sizes only. It does
not read file contents, print environment variables, delete backups, or alter
the MCP, gateway, evidence graph, or tenant workspaces.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from operations_brain.local_monitor import build_health_report  # noqa: E402

BACKUP_ROOT = ROOT / "work" / "release-backups"
CONTAINER = "operations-intelligence-core"
GATEWAY = "https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev"
TUNNEL_TASK = "Operations Intelligence MCP Tunnel"
UPDATER_TASK = "OperationsIntelligenceCoreUpdate"
MAX_STORAGE_FILES = 100_000
BACKUP_REVIEW_DAYS = 90
BACKUP_REVIEW_BYTES = 1_073_741_824
RUNTIME_REVIEW_BYTES = 1_073_741_824
IMAGE_PATTERN = re.compile(r"^operations-intelligence-core:[0-9a-f]{12}$")


def command(*args: str, timeout: int = 15) -> str:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError("command_unavailable")
    return result.stdout.strip()


def docker_inspect(template: str) -> str:
    return command("docker", "inspect", "--type", "container", "--format", template, CONTAINER)


def http_status(url: str) -> tuple[int | None, str | None]:
    request = urllib.request.Request(url, headers={"User-Agent": "OperationsIntelligence-PilotHealth/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            return response.status, None
    except urllib.error.HTTPError as error:
        return error.code, None
    except (OSError, TimeoutError, ValueError):
        return None, "unreachable"


def task_info(task_name: str) -> dict[str, Any]:
    escaped = task_name.replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop'; "
        f"$t=Get-ScheduledTask -TaskName '{escaped}' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { [pscustomobject]@{exists=$false} | ConvertTo-Json -Compress; exit 0 }; "
        f"$i=Get-ScheduledTaskInfo -TaskName '{escaped}'; "
        "$next=$null; if ($null -ne $i.NextRunTime) { $next=$i.NextRunTime.ToString('o') }; "
        "[pscustomobject]@{exists=$true;state=[string]$t.State;last_result=$i.LastTaskResult;next_run=$next} | ConvertTo-Json -Compress"
    )
    return json.loads(command("pwsh", "-NoProfile", "-NonInteractive", "-Command", script, timeout=10))


def backup_summary(now: datetime) -> dict[str, Any]:
    folders = []
    total_bytes = 0
    if BACKUP_ROOT.exists():
        for entry in BACKUP_ROOT.iterdir():
            try:
                if entry.is_dir() and not entry.is_symlink():
                    stat = entry.stat(follow_symlinks=False)
                    folders.append((entry, stat.st_mtime))
                    for current, directories, files in os.walk(entry, followlinks=False):
                        directories[:] = [name for name in directories if not (Path(current) / name).is_symlink()]
                        for name in files:
                            item = Path(current) / name
                            if item.is_symlink():
                                continue
                            try:
                                total_bytes += item.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
            except OSError:
                continue
    oldest_age_days = None
    if folders:
        oldest_age_days = max(0, int((now.timestamp() - min(item[1] for item in folders)) // 86400))
    return {"backup_count": len(folders), "backup_bytes": total_bytes, "oldest_backup_age_days": oldest_age_days}


def runtime_storage() -> dict[str, Any]:
    inspect_code = r"""
import json, os
from pathlib import Path
roots = {
    'public_database': Path('/app/runtime/global_evidence.sqlite3'),
    'legacy_public_graph_snapshot': Path('/app/runtime/public_evidence_graph.json'),
    'private_workspace': Path('/app/runtime/workspaces'),
}
result = {'files_scanned': 0, 'truncated': False}
for label, root in roots.items():
    total = 0
    count = 0
    if root.is_file() and not root.is_symlink():
        total = root.stat(follow_symlinks=False).st_size
        count = 1
    elif root.is_dir() and not root.is_symlink():
        for current, directories, files in os.walk(root, followlinks=False):
            directories[:] = [name for name in directories if not (Path(current) / name).is_symlink()]
            for name in files:
                path = Path(current) / name
                if path.is_symlink():
                    continue
                try:
                    total += path.stat(follow_symlinks=False).st_size
                    count += 1
                    if count >= 100000:
                        result['truncated'] = True
                        break
                except OSError:
                    pass
            if result['truncated']:
                break
    result[label + '_bytes'] = total
    result[label + '_files'] = count
    result['files_scanned'] += count
print(json.dumps(result, sort_keys=True))
"""
    raw = command("docker", "exec", CONTAINER, "python", "-c", inspect_code, timeout=30)
    result = json.loads(raw)
    result["total_bytes"] = sum(
        int(result.get(f"{label}_bytes", 0)) for label in ("public_database", "public_graph", "private_workspace")
    )
    return result


def signed_core_smoke() -> dict[str, Any]:
    smoke_code = r"""
import asyncio, json, os
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from operations_brain.contracts import TenantContext
from operations_brain.tenancy import sign_gateway_context

async def run():
    secret = os.environ.get('MCP_GATEWAY_SHARED_SECRET', '')
    tenants = [value.strip() for value in os.environ.get('OPERATIONS_BRAIN_ALLOWED_TENANTS', '').split(',') if value.strip()]
    if len(secret) < 24 or not tenants:
        raise RuntimeError('missing_core_signature_configuration')
    context = TenantContext(tenant_id=tenants[0], subject_id='local-health-check',
        scopes=('evidence.read','scenario.run','evidence.stage','evidence.promote','workspace.ingest','workspace.read','admin'),
        origin='gateway')
    headers = sign_gateway_context(context, secret)
    async with httpx2.AsyncClient(headers=headers, timeout=12) as client:
        async with streamable_http_client('http://127.0.0.1:8000/mcp', http_client=client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                if 'calculate_landed_cost' not in names or 'run_workspace_operational_flow' not in names:
                    raise RuntimeError('essential_tool_missing')
                result = await session.call_tool('calculate_landed_cost', {'scenario': {'quantity': 2, 'unit_price': 10}})
                if result.is_error:
                    raise RuntimeError('synthetic_calculation_failed')
                status = await session.call_tool('get_connection_status')
                if status.is_error:
                    raise RuntimeError('connection_status_failed')
                print(json.dumps({'ok': True, 'tool_count': len(names), 'synthetic_calculation': 'passed'}))

asyncio.run(run())
"""
    output = command("docker", "exec", CONTAINER, "/app/.venv/bin/python", "-c", smoke_code, timeout=25)
    result = json.loads(output)
    if result.get("ok") is not True or not isinstance(result.get("tool_count"), int) or result["tool_count"] < 2:
        raise RuntimeError("core_smoke_failed")
    return result


def collect_report() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, severity: str, summary: str) -> None:
        checks.append({"name": name, "status": "ok" if ok else "failed", "severity": severity, "summary": summary})

    status = "unknown"
    image = ""
    try:
        status = docker_inspect("{{.State.Status}}")
        image = docker_inspect("{{.Config.Image}}")
        ports = docker_inspect(
            "{{range $port, $bindings := .HostConfig.PortBindings}}{{range $bindings}}{{printf \"%s:%s:%s \" .HostIp .HostPort $port}}{{end}}{{end}}"
        )
        mounts = docker_inspect(
            "{{range .Mounts}}{{if and (eq .Type \"volume\") (eq .Destination \"/app/runtime\")}}{{.Name}}{{end}}{{end}}"
        )
        restart = docker_inspect("{{.HostConfig.RestartPolicy.Name}}")
        add("core_running", status == "running", "critical", "Private core is running" if status == "running" else "Private core is not running")
        add("release_image", bool(IMAGE_PATTERN.fullmatch(image)), "critical", "Core image has a commit-pinned release tag" if IMAGE_PATTERN.fullmatch(image) else "Core image tag is unexpected")
        private_binding = "127.0.0.1:8800:8000/tcp" in ports
        add("loopback_only", private_binding, "critical", "Core port is bound to loopback" if private_binding else "Expected loopback port binding is missing")
        add("runtime_volume", mounts == "operations-intelligence-runtime", "critical", "Expected runtime volume is mounted" if mounts == "operations-intelligence-runtime" else "Expected runtime volume mount is missing")
        add("container_restart_policy", restart == "unless-stopped", "warning", "Container restart policy is enabled" if restart == "unless-stopped" else "Container restart policy needs review")
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        add("core_inspection", False, "critical", "Docker inspection failed")

    health_status, _ = http_status(f"{GATEWAY}/healthz")
    add("gateway_health", health_status == 200, "critical", "HTTPS gateway health endpoint returned 200" if health_status == 200 else "HTTPS gateway health endpoint is unavailable")
    mcp_status, _ = http_status(f"{GATEWAY}/mcp")
    add("anonymous_denied", mcp_status == 401, "critical", "Anonymous MCP request remains denied" if mcp_status == 401 else "Anonymous MCP endpoint did not return 401")

    if status == "running":
        try:
            core_smoke = signed_core_smoke()
            add("signed_core_mcp", True, "critical", "Signed MCP session and synthetic landed-cost call passed")
        except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            core_smoke = None
            add("signed_core_mcp", False, "critical", "Signed MCP health check failed")
    else:
        core_smoke = None
        add("signed_core_mcp", False, "critical", "Signed MCP health check skipped because the core is down")

    try:
        tunnel = task_info(TUNNEL_TASK)
        add("tunnel_task", tunnel.get("exists") is True and tunnel.get("state") == "Running", "critical", "Cloudflare tunnel task is running" if tunnel.get("state") == "Running" else "Cloudflare tunnel task is not running")
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
        add("tunnel_task", False, "critical", "Could not inspect the Cloudflare tunnel task")

    try:
        updater = task_info(UPDATER_TASK)
        updater_ok = updater.get("exists") is True and updater.get("state") != "Disabled" and updater.get("last_result") == 0
        add("auto_updater_task", updater_ok, "warning", "CI-gated updater task is enabled and last run succeeded" if updater_ok else "CI-gated updater task needs review")
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
        updater = {}
        add("auto_updater_task", False, "warning", "Could not inspect the CI-gated updater task")

    retention = backup_summary(now)
    backup_age = retention["oldest_backup_age_days"]
    retention_ok = (
        retention["backup_count"] > 0
        and retention["backup_bytes"] < BACKUP_REVIEW_BYTES
        and (backup_age is None or backup_age < BACKUP_REVIEW_DAYS)
    )
    add("backup_retention_review", retention_ok, "warning", "Public-evidence backup footprint is within review thresholds" if retention_ok else "Review backup age/count/size; report never deletes backups")

    storage = None
    if status == "running":
        try:
            storage = runtime_storage()
            add("runtime_storage", storage["total_bytes"] < RUNTIME_REVIEW_BYTES and not storage["truncated"], "warning", "Runtime storage is within review thresholds" if storage["total_bytes"] < RUNTIME_REVIEW_BYTES and not storage["truncated"] else "Review aggregate runtime storage; report never reads or deletes file contents")
        except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            add("runtime_storage", False, "warning", "Could not collect aggregate runtime-storage size")
    else:
        add("runtime_storage", False, "warning", "Runtime storage could not be checked while the core is down")

    report = build_health_report(checks, retention=retention, runtime_storage=storage, checked_at=now)
    report["release"] = {"image": image or None, "updater_task_state": updater.get("state")}
    report["signed_core"] = core_smoke
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "work" / "local-health-report.json")
    args = parser.parse_args()
    try:
        report = collect_report()
    except Exception as error:
        report = build_health_report(
            [{"name": "report_generation", "status": "failed", "severity": "critical", "summary": type(error).__name__}],
            retention={"backup_count": 0, "backup_bytes": 0, "oldest_backup_age_days": None},
            runtime_storage=None,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, args.output)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["overall"] == "healthy" else 1


if __name__ == "__main__":
    raise SystemExit(main())
