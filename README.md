# DGX Spark vLLM

vLLM model profiles plus one shared observability stack (Grafana, Prometheus, Phoenix).

| Profile        | Models                        | Ports      |
|----------------|-------------------------------|------------|
| `qwen3.6-solo` | Qwen3.6-35B-A3B               | 8001       |
| `qwen3.6+3.8`  | Qwen3.6-35B-A3B + Qwen3.8-27B | 8001, 8000 |
| `qwen4-solo`   | Qwen4-35B-A3B                 | 8002       |

Run every command from the repo root.

## First-time setup

```bash
cp observability/.env.example observability/.env   # then set GRAFANA_ADMIN_PASSWORD
chmod 600 observability/.env
docker volume create dgx-vllm-prometheus-data
docker volume create dgx-vllm-grafana-data
docker volume create dgx-vllm-phoenix-data
```

## Start

```bash
docker compose -f observability/compose.yaml up -d

P=qwen3.6-solo        # or: P=qwen3.6+3.8, P=qwen4-solo
docker compose -f $P/compose.yaml up -d --wait --wait-timeout 900
until curl -sf localhost:8000/health; do sleep 10; done   # qwen3.6+3.8 only
./scripts/profile.sh register $P
```

Loading takes about 5 min (solo) or about 13 min (dual). Follow it with `docker compose -f $P/compose.yaml logs -f`.

## Switch profile

```bash
./scripts/profile.sh unregister $P
docker compose -f $P/compose.yaml down
```

Then repeat **Start** with the other profile.

## Stop everything

```bash
./scripts/profile.sh unregister $P
docker compose -f $P/compose.yaml down
docker compose -f observability/compose.yaml down
```

Never add `-v` to `down`.

## Access from your laptop

Add these lines to `~/.ssh/config` (Windows: `%USERPROFILE%\.ssh\config`), then reconnect:

```sshconfig
Host spark
    HostName <spark-host-or-ip>
    User <username>
    LocalForward 8001 127.0.0.1:8001
    LocalForward 8000 127.0.0.1:8000
    LocalForward 8002 127.0.0.1:8002
    LocalForward 3000 127.0.0.1:3000
    LocalForward 9090 127.0.0.1:9090
    LocalForward 6006 127.0.0.1:6006
```

- Models: <http://localhost:8001/v1/models>, <http://localhost:8000/v1/models>, <http://localhost:8002/v1/models>
- Grafana: <http://localhost:3000> (`admin` / password from `observability/.env`)
- Prometheus targets: <http://localhost:9090/targets>
- Phoenix traces: <http://localhost:6006>

## OpenCode

Merge `<profile>/opencode/opencode.json` into `~/.config/opencode/opencode.json`, then restart OpenCode.

## Stress test

```bash
./stress_test.py $P    # results: $P/stress-<timestamp>.csv
```

## Add a profile

```bash
cp -r qwen3.6-solo qwen4
```

Then edit:
- `qwen4/compose.yaml`: unique `name:`, service name and network alias; model, settings, host port.
- `qwen4/targets.yml`: the alias and port, plus the `profile` and `model` labels.
- `qwen4/opencode/opencode.json`: model name and port.

Start it as above with `P=qwen4`. Grafana's **vLLM Overview** dashboard picks it up automatically.

Optional: `qwen4/dashboards/*.json` for extra dashboards. Each one needs a unique `uid`.
