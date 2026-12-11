#!/usr/bin/env python3
"""
Lemon — Rumman Ecosystem Orchestrator

Usage:
  lemon up [services...]     Start services (all by default)
  lemon down [services...]   Stop services
  lemon status               Show service status
  lemon setup                Run database migrations
  lemon dev                  Start core stack: sanca + salak + orange + lime

One command to run the entire Rumman ecosystem.
Zero heavy dependencies — pure Python stdlib.
"""

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

# Try toml from stdlib (3.11+) or fallback
try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        print("Error: need tomli package. Run: pip install tomli")
        sys.exit(1)

LEMON_ROOT = Path(__file__).resolve().parent.parent
SERVICES_FILE = LEMON_ROOT / "services.toml"
PID_DIR = Path("/tmp/lemon-pids")
STOP_TIMEOUT = 5.0
SETUP_TIMEOUT = 300


def load_config() -> Dict:
    """Load the whole services.toml (base_dir + service registry)."""
    if not SERVICES_FILE.exists():
        print(f"Error: {SERVICES_FILE} not found")
        sys.exit(1)
    with open(SERVICES_FILE, "rb") as f:
        return tomllib.load(f)


def get_base_dir(config: Dict) -> Path:
    """Workspace root where service repos live (default: parent of the lemon repo)."""
    raw = os.path.expanduser(str(config.get("base_dir", "..")))
    base = Path(raw)
    if not base.is_absolute():
        base = LEMON_ROOT / base
    return base.resolve()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_pid(name: str) -> Optional[int]:
    pid_file = PID_DIR / f"{name}.pid"
    if not pid_file.exists():
        return None
    try:
        return int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return None


def is_running(name: str) -> bool:
    """True only if the PID file points at a live process group owned by lemon."""
    pid = _read_pid(name)
    if pid is None:
        return False
    pid_file = PID_DIR / f"{name}.pid"
    if not _pid_alive(pid):
        pid_file.unlink(missing_ok=True)
        return False
    try:
        pgid = os.getpgid(pid)
    except (ProcessLookupError, OSError):
        pid_file.unlink(missing_ok=True)
        return False
    if pgid != pid:
        # Not a lemon session leader (stale PID, or PID reused by another process).
        pid_file.unlink(missing_ok=True)
        return False
    return True


def _tail(text: str, lines: int = 8) -> str:
    rows = [row for row in text.strip().splitlines() if row.strip()]
    return "\n".join(rows[-lines:])


def start_service(name: str, svc: Dict, base_dir: Path) -> bool:
    """Start a single service. Returns True when it is up and the PID is recorded."""
    svc_dir = base_dir / svc["dir"]
    if not svc_dir.exists():
        print(f"  ⚠️  {name}: directory not found ({svc_dir})")
        return False

    PID_DIR.mkdir(parents=True, exist_ok=True)
    emoji = svc.get("emoji", "•")
    log_file = PID_DIR / f"{name}.log"
    print(f"  {emoji}  Starting {svc['name']} on port {svc['port']}...")

    try:
        with open(log_file, "a") as log:
            log.write(
                f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} · {svc['command']} · {svc_dir} ===\n"
            )
            log.flush()
            proc = subprocess.Popen(
                svc["command"],
                shell=True,
                cwd=str(svc_dir),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                preexec_fn=os.setsid,
            )
    except Exception as e:
        print(f"  ❌ {name}: failed to start — {e}")
        return False

    # Catch commands that die instantly (missing target, bad cwd, port clash).
    time.sleep(0.5)
    if proc.poll() is not None:
        print(f"  ❌ {name}: exited immediately (exit {proc.returncode}) — see {log_file}")
        try:
            print("     " + _tail(log_file.read_text(), 5).replace("\n", "\n     "))
        except OSError:
            pass
        return False

    (PID_DIR / f"{name}.pid").write_text(str(proc.pid))
    return True


def stop_service(name: str) -> bool:
    """Stop a single service process group. Returns True when nothing is left alive."""
    pid_file = PID_DIR / f"{name}.pid"
    pid = _read_pid(name)
    if pid is None:
        pid_file.unlink(missing_ok=True)
        print(f"  ⚪ {name}: not running")
        return True

    if not _pid_alive(pid):
        pid_file.unlink(missing_ok=True)
        print(f"  ⚪ {name}: already stopped (removed stale PID file)")
        return True

    try:
        pgid = os.getpgid(pid)
    except (ProcessLookupError, OSError):
        pid_file.unlink(missing_ok=True)
        print(f"  ⚪ {name}: already stopped (removed stale PID file)")
        return True

    if pgid != pid:
        pid_file.unlink(missing_ok=True)
        print(f"  ⚠️  {name}: stale PID file (PID {pid} is not a lemon process group), removed")
        return True

    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pid_file.unlink(missing_ok=True)
        print(f"  🛑 {name}: stopped")
        return True
    except OSError as e:
        print(f"  ❌ {name}: failed to stop — {e}")
        return False

    deadline = time.monotonic() + STOP_TIMEOUT
    while time.monotonic() < deadline:
        if not _group_alive(pgid):
            break
        time.sleep(0.1)

    if _group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and _group_alive(pgid):
            time.sleep(0.1)

    pid_file.unlink(missing_ok=True)
    if _group_alive(pgid):
        print(f"  ❌ {name}: process group {pgid} survived SIGKILL")
        return False

    print(f"  🛑 {name}: stopped")
    return True


def _select(services: Dict, names: Optional[list]) -> Tuple[Dict, list]:
    """Pick requested services (in argument order) and report unknown names."""
    if not names:
        return dict(services), []
    unknown = [name for name in names if name not in services]
    return {name: services[name] for name in names if name in services}, unknown


def _report_unknown(unknown: list, services: Dict):
    print(f"  ❌ Unknown service(s): {', '.join(unknown)}")
    print(f"     Available: {', '.join(services)}")


def cmd_up(services: Dict, base_dir: Path, names: Optional[list] = None) -> int:
    """Start specified services or all. Returns process exit code."""
    targets, unknown = _select(services, names)
    if unknown:
        _report_unknown(unknown, services)
        return 1
    if not targets:
        print("No matching services found.")
        return 1

    print(f"\n🍋 Lemon starting {len(targets)} service(s)...\n")

    started, skipped, failed = 0, 0, []
    for name, svc in targets.items():
        if is_running(name):
            print(f"  🟢 {name}: already running")
            skipped += 1
            continue
        if start_service(name, svc, base_dir):
            started += 1
        else:
            failed.append(name)

    print(f"\n✅ Started {started} service(s).")
    if skipped:
        print(f"   Already running: {skipped}")
    print(f"   PIDs saved in {PID_DIR}/")
    print(f"   Logs: {PID_DIR}/*.log")
    print(f"   Run 'lemon status' to check.\n")

    if failed:
        print(f"❌ Failed to start {len(failed)} service(s): {', '.join(failed)}")
        return 1
    return 0


def cmd_down(services: Dict, base_dir: Path, names: Optional[list] = None) -> int:
    """Stop specified services or all. Returns process exit code."""
    targets, unknown = _select(services, names)
    if unknown:
        _report_unknown(unknown, services)
        return 1
    if not targets:
        print("No matching services found.")
        return 1

    print(f"\n🍋 Lemon stopping {len(targets)} service(s)...\n")
    failed = [name for name in targets if not stop_service(name)]

    if failed:
        print(f"\n❌ Failed to stop {len(failed)} service(s): {', '.join(failed)}\n")
        return 1
    print(f"\n✅ All stopped.\n")
    return 0


def cmd_status(services: Dict, base_dir: Path) -> int:
    """Show status of all services."""
    print("\n🍋 Rumman Ecosystem Status\n")
    print(f"  {'Service':<12} {'Port':<6} {'Dir':<5} {'Process':<8}")
    print("-" * 40)

    for name, svc in services.items():
        svc_dir = base_dir / svc["dir"]
        dir_mark = "📁" if svc_dir.exists() else "❌"
        running = is_running(name)
        run_mark = "🟢" if running else "⚪"
        state = "running" if running else "stopped"
        print(f"  {svc['name']:<12} {svc['port']:<6} {dir_mark:<5} {run_mark} {state}")

    print("\n  🟢 running   ⚪ stopped   📁 dir exists   ❌ dir missing")
    print(f"  Base dir: {base_dir}")
    print(f"  PIDs: {PID_DIR}/\n")
    return 0


def cmd_setup(services: Dict, base_dir: Path) -> int:
    """Run each service's configured migration command."""
    targets = [(name, svc) for name, svc in services.items() if svc.get("migrate")]
    if not targets:
        print("No services declare a migrate command.")
        return 0

    print(f"\n🍋 Lemon setup — running migrations...\n")
    failed = []

    for name, svc in targets:
        svc_dir = base_dir / svc["dir"]
        command = svc["migrate"]
        emoji = svc.get("emoji", "•")
        if not svc_dir.exists():
            print(f"  ⚠️  {svc['name']}: directory not found ({svc_dir}), skipping")
            failed.append(name)
            continue

        print(f"  {emoji}  {svc['name']} — {command}")
        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=str(svc_dir),
                capture_output=True,
                text=True,
                timeout=SETUP_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            print(f"     ❌ timeout after {SETUP_TIMEOUT}s")
            failed.append(name)
            continue
        except Exception as e:
            print(f"     ❌ {e}")
            failed.append(name)
            continue

        if result.returncode == 0:
            print(f"     ✅ Migrations applied")
        else:
            print(f"     ❌ failed (exit {result.returncode})")
            output = result.stderr.strip() or result.stdout.strip()
            if output:
                print("     " + _tail(output, 6).replace("\n", "\n     "))
            failed.append(name)

    if failed:
        print(f"\n❌ Setup failed for: {', '.join(failed)}\n")
        return 1
    print(f"\n✅ Setup complete.\n")
    return 0


def cmd_dev(services: Dict, base_dir: Path) -> int:
    """Start core development stack: IAM + inventory + sales + finance."""
    core = ["sanca", "salak", "orange", "lime"]
    return cmd_up(services, base_dir, core)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="🍋 Lemon — Rumman Ecosystem Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  lemon up                  Start all services
  lemon up salak orange     Start only Salak + Orange
  lemon down                Stop all services
  lemon status              Show what's running
  lemon setup               Run all migrations
  lemon dev                 Start core dev stack (IAM + inventory + sales + finance)
        """,
    )

    sub = parser.add_subparsers(dest="command", help="Command")

    up_parser = sub.add_parser("up", help="Start services")
    up_parser.add_argument("services", nargs="*", help="Services to start (default: all)")

    down_parser = sub.add_parser("down", help="Stop services")
    down_parser.add_argument("services", nargs="*", help="Services to stop (default: all)")

    sub.add_parser("status", help="Show service status")
    sub.add_parser("setup", help="Run migrations for all services")
    sub.add_parser("dev", help="Start core dev stack")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 1

    config = load_config()
    services = config.get("services", {})
    base_dir = get_base_dir(config)

    if args.command == "up":
        return cmd_up(services, base_dir, args.services or None)
    if args.command == "down":
        return cmd_down(services, base_dir, args.services or None)
    if args.command == "status":
        return cmd_status(services, base_dir)
    if args.command == "setup":
        return cmd_setup(services, base_dir)
    if args.command == "dev":
        return cmd_dev(services, base_dir)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
