# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Proof of Concept demonstrating a **"Process as a Service"** architecture that simulates differentiated cloud computing without Docker/K8s overhead. The core concept: **One User = One Process + One SQLite DB**.

## Architecture

Three main components:

1. **Manager.py (Scheduler/Gateway)** - Entry point handling:
   - Traffic routing based on user tier
   - Process lifecycle management (spawn/kill)
   - Resource monitoring and cost tracking

2. **Worker.py (Compute Unit)** - Per-user isolated process that:
   - Binds to a random port
   - Serves only one user
   - Accesses only `./data/{user_id}.db`

3. **Monolith baseline** - Traditional single-server comparison

## Service Tier Logic

- **VIP Users**: Pre-warmed processes, always listening, nanosecond routing (<10ms response)
- **Free Users**: Cold-start on demand, process spawned per request (>1500ms first request), killed after idle timeout

## Tech Stack

- Python with `subprocess` for process management
- `psutil` for resource monitoring
- SQLite for per-user data isolation

## Testing Commands

```bash
# VIP user test (expect <10ms)
curl -H "X-User-ID: user_vip_1" localhost:8080/api

# Free user test (expect >1500ms first, <10ms subsequent)
curl -H "X-User-ID: user_free_1" localhost:8080/api

# Load testing
ab -n 100 -c 10 -H "X-User-ID: user_free_1" http://localhost:8080/api
```

## Key Metrics to Track

- Response latency (VIP vs Free vs Monolith)
- Memory consumption over time
- Virtual cost model: memory_mb * $0.01 * hours
