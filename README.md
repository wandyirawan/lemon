# Lemon — Rumman Ecosystem Orchestrator

One command to run them all. 🍋

Lemon is the service orchestrator for the **Rumman** ecosystem.
It starts, stops, and monitors all microservices with zero heavy dependencies — pure Python stdlib.

## Why Lemon?

You could start each service manually:

```bash
cd sanca   && make dev &
cd salak   && make dev &
cd orange  && make dev &
cd lime    && make dev &
```

Or... just:

```bash
uv run lemon dev
```

Lemon reads `services.toml`, spawns each service as a subprocess, tracks PIDs, and
provides status monitoring. Designed for development and low-resource production (VPS 1GB, Raspberry Pi).

## Quick Start

### Install

```bash
git clone https://github.com/wandyirawan/lemon.git
cd lemon
uv sync
```

### Usage

All commands run from the `lemon/` directory:

```bash
# Show which services are running
uv run lemon status

# Start core dev stack (IAM + inventory + sales + finance)
uv run lemon dev

# Start all services
uv run lemon up

# Start specific services
uv run lemon up salak orange

# Run all database migrations (needs each service DB up)
uv run lemon setup

# Stop everything
uv run lemon down
```

`python lemon/main.py <command>` works too, without `uv`.

## Commands

| Command | Description |
|---------|-------------|
| `lemon up [services...]` | Start services (all by default). Exits non-zero if a service fails to start. |
| `lemon down [services...]` | Stop services (all by default). Sends SIGTERM to the process group, SIGKILL after timeout. |
| `lemon status` | Show each service, its port, whether its directory exists, and whether it is running. |
| `lemon setup` | Run the `migrate` command of every registered service (`make migrate` → `sqlx migrate run`). |
| `lemon dev` | Start core stack: sanca + salak + orange + lime |

## Service Registry

Lemon reads `services.toml` to know what to manage:

```toml
base_dir = ".."          # workspace root, relative to the lemon repo (~/Sandbox)

[services.orange]
name = "Orange"
dir = "orange"           # relative to base_dir
port = 4003
command = "make dev"
migrate = "make migrate" # optional — used by `lemon setup`
emoji = "🍊"
```

Add new services by adding entries — no code changes needed.

## Services

| Service | Domain | Port | Command |
|---------|--------|------|---------|
| Sanca | IAM (users, apps, JWT/JWKS) | 8080 | `make dev` |
| Salak | Inventory | 4002 | `make dev` |
| Orange | Sales | 4003 | `make dev` |
| Granate | Catalog | 4004 | `make run` |
| Lime | Finance | 4005 | `make dev` |
| Belimbing | Procurement | 4006 | `make dev` |
| Pome | Backoffice dashboard | 4021 | `bun run dev` |

## Architecture

```
lemon/
├── lemon/
│   ├── __init__.py
│   └── main.py          # CLI + process management
├── services.toml         # Service registry
├── pyproject.toml        # uv project config
└── README.md
```

Each service runs as a subprocess with its own session/process group. Lemon stores PIDs
in `/tmp/lemon-pids/` and logs in `/tmp/lemon-pids/*.log`.

## How It Works

1. **Start**: `lemon up` reads `services.toml`, resolves each `dir` against `base_dir`,
   `cd` into it, runs the configured `command`, and saves PID + logs. A service that
   dies immediately is reported as a failure.
2. **Status**: checks PID files, verifies the process group leader is still alive,
   and drops stale PID files.
3. **Stop**: sends SIGTERM to the process group, waits up to 5s, then SIGKILL.
4. **Setup**: runs each service's `migrate` command (`sqlx migrate run`) in sequence and
   exits non-zero if any of them fails.

## Prerequisites

- Python >= 3.12
- [uv](https://github.com/astral-sh/uv)
- All service repos cloned as siblings (e.g., `~/Sandbox/salak`, `~/Sandbox/orange`, etc.)
- Service databases running before `lemon setup` — see `../jambu/README.md`.
  Lemon does NOT manage infrastructure; it only orchestrates Rumman services.

## License

MIT

---

Part of the **Rumman** ecosystem — One lemon to rule them all.
