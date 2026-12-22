# DGX Spark vLLM

vLLM model profiles plus one shared observability stack (Grafana, Prometheus, Phoenix) and two chat UIs (Open WebUI, AnythingLLM).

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
```

`./start.sh` creates the Docker network and volumes on first run.

## Start / switch

```bash
./start.sh qwen4-solo     # or qwen3.6-solo, qwen3.6+3.8
```

Starts observability, stops any other running profile, starts the model, waits until it is healthy, registers it with Prometheus and AnythingLLM (`profile.py`), and starts the chat UIs. Loading takes about 5 min (solo) or about 13 min (dual). Follow it with `docker compose -f <profile>/compose.yaml logs -f`.

## Stop

```bash
./stop.sh    # stops the running model, the chat UIs and observability
```

Never run `docker compose down -v`: it deletes the volumes.

## Access from your laptop

Add these lines to `~/.ssh/config` (Windows: `%USERPROFILE%\.ssh\config`), then reconnect:

```sshconfig
Host spark
    HostName <spark-host-or-ip>
    User <username>
    LocalForward 8001 127.0.0.1:8001
    LocalForward 8000 127.0.0.1:8000
    LocalForward 8002 127.0.0.1:8002
    LocalForward 8740 127.0.0.1:8740
    LocalForward 8741 127.0.0.1:8741
    LocalForward 8742 127.0.0.1:8742
    LocalForward 8743 127.0.0.1:8743
    LocalForward 8744 127.0.0.1:8744
```

- Models: <http://localhost:8001/v1/models>, <http://localhost:8000/v1/models>, <http://localhost:8002/v1/models>
- Open WebUI: <http://localhost:8740>
- AnythingLLM: <http://localhost:8741>
- Grafana: <http://localhost:8742> (`admin` / password from `observability/.env`)
- Prometheus targets: <http://localhost:8743/targets>
- Phoenix traces: <http://localhost:8744>

Apart from the models, every port is in 8740–8746: also Phoenix OTLP gRPC (8745) and dcgm-exporter (8746), which are not forwarded.

## Chat UIs

Both run in `chat/compose.yaml` and reach the models over the shared Docker network `dgx-vllm`, not the host ports.

- **Open WebUI** lists the models of whichever profile is running. The first account you create becomes the admin. It reads its connections from `compose.yaml` only on first start; after that, manage them under *Admin Settings > Connections*.
- **AnythingLLM** uses one model: the running profile's, set by `./start.sh` (for `qwen3.6+3.8`, Qwen3.6). Its context size is the model's `--max-model-len`. It starts without a password: turn on multi-user mode under *Settings > Security* if others can reach it.

## OpenCode

Merge `<profile>/opencode/opencode.json` into `~/.config/opencode/opencode.json`, then restart OpenCode.

## Stress test

```bash
./stress_test.py qwen4-solo    # results: qwen4-solo/stress-<timestamp>.csv
```

## Add a profile

```bash
cp -r qwen3.6-solo qwen4
```

Then edit:
- `qwen4/compose.yaml`: unique `name:`, service name and network alias; model, settings, host port.
- `qwen4/targets.yml`: the alias and port, plus the `profile` and `model` labels.
- `qwen4/opencode/opencode.json`: model name and port.
- With more than one model: label the one AnythingLLM should use with `dgx.chat: "true"` (see `qwen3.6+3.8/compose.yaml`).
- `chat/compose.yaml`: add the alias and port to `OPENAI_API_BASE_URLS` (and one more `none` to `OPENAI_API_KEYS`); for an existing Open WebUI, add the connection in its admin settings instead.

Start it with `./start.sh qwen4`. Grafana's **vLLM Overview** dashboard picks it up automatically.

Optional: `qwen4/dashboards/*.json` for extra dashboards. Each one needs a unique `uid`.
