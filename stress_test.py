#!/usr/bin/env python3
"""Stress test for every vLLM service in <config-folder>/compose.yaml.

One parameter, the config folder. Limits are read from its compose.yaml (served model name, host port,
container, --max-model-len, --max-num-seqs, --max-num-batched-tokens) and
all models are pushed to those limits at the same time.

Phases (run on all models simultaneously, each phase waits for all requests):
  1. decode   - 2x max-num-seqs concurrent requests (full batch + a full queue),
                short story prompt, forced 32k-token output.
  2. context  - 2x max-num-seqs concurrent requests, each filling the ENTIRE
                context window: prompt up to max-model-len minus 8k, output
                forced to use the rest, so prompt+output == max-model-len.

Prompts are randomised so prefix caching can't skip work; outputs ignore EOS
so every request generates its full length. A monitor thread watches host
memory, container restarts / OOM kills and /health. On a crash it prints the
container's last log lines and stops the test.

Usage:  ./stress_test.py qwen3.6+3.8

Results are written to <config-folder>/stress-<timestamp>.csv (git-ignored).
"""
import csv
import json
import random
import string
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_DIR = None  # set in main() from the folder argument
COMPOSE = None

DECODE_TOKENS = 32768        # phase 1 forced output length
CONTEXT_OUTPUT = 8192        # phase 2 minimum output; prompt takes the rest
QUEUE_FACTOR = 2             # concurrent requests = QUEUE_FACTOR * max-num-seqs
REQUEST_TIMEOUT = 4 * 3600   # seconds
MONITOR_INTERVAL = 10        # seconds

STORY_THEMES = [
    "a lighthouse keeper who discovers the sea is receding", "a heist on a generation starship",
    "two rival bakers in 1920s Rotterdam", "a cartographer mapping a city that rearranges itself",
    "an AI that inherits a vineyard", "a polar expedition that finds a warm valley",
    "a detective in a city where it always rains upward", "a family of clockmakers and a stolen hour",
]
WORDS = ["".join(random.choices(string.ascii_lowercase, k=random.randint(3, 9))) for _ in range(5000)]

stop_event = threading.Event()
crash_event = threading.Event()
print_lock = threading.Lock()


def log(msg):
    with print_lock:
        print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- compose ---

def load_compose():
    # `docker compose config` resolves anchors and ${VAR:-default} port overrides.
    out = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "config", "--format", "json"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def container_for(service, svc):
    if svc.get("container_name"):
        return svc["container_name"]
    # Compose generates names such as <project>-<service>-1; ask Compose for the actual container.
    out = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "ps", "-a", "--format", "{{.Name}}", service],
                         capture_output=True, text=True).stdout.split()
    return out[0] if out else service


def flag(cmd, name, default=None):
    for i, a in enumerate(cmd):
        if a == name and i + 1 < len(cmd):
            return cmd[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def host_port(service, container_port):
    for p in service.get("ports", []):
        if isinstance(p, dict):
            if int(p.get("target", 0)) == container_port:
                return int(p.get("published", container_port))
            continue
        parts = str(p).split("/")[0].split(":")
        if int(parts[-1]) == container_port:
            return int(parts[-2]) if len(parts) >= 2 else container_port
    return container_port


def discover_models():
    services = load_compose()["services"]
    models = {}
    for name, svc in services.items():
        entry = svc.get("entrypoint") or []
        entry = entry.split() if isinstance(entry, str) else entry
        cmd = svc.get("command") or []
        cmd = cmd.split() if isinstance(cmd, str) else [str(c) for c in cmd]
        full = entry + cmd
        if "vllm" not in " ".join(full) or "serve" not in full:
            continue
        model_path = cmd[0] if cmd and not cmd[0].startswith("-") else flag(full, "--model")
        cport = int(flag(full, "--port", 8000))
        models[name] = {
            "service": name,
            "name": flag(full, "--served-model-name", model_path),
            "container": container_for(name, svc),
            "port": host_port(svc, cport),
            "max_len": int(flag(full, "--max-model-len")),
            "max_seqs": int(flag(full, "--max-num-seqs", 256)),
            "batched": int(flag(full, "--max-num-batched-tokens", 0)),
            "gpu_util": flag(full, "--gpu-memory-utilization", "0.9"),
        }
    if not models:
        sys.exit(f"No vLLM services found in {COMPOSE}")
    return models


# ----------------------------------------------------------------- helpers ---

def http_json(url, payload=None, timeout=10):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def healthy(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5)
        return True
    except Exception:
        return False


def docker_state(container):
    try:
        out = subprocess.run(
            ["docker", "inspect", "-f",
             "{{.RestartCount}}|{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{.State.StartedAt}}",
             container], capture_output=True, text=True, timeout=10).stdout.strip()
        rc, status, code, oom, started = out.split("|")
        return {"restarts": int(rc), "status": status, "exit": code, "oom": oom, "started": started}
    except Exception:
        return None


def mem_available_gib():
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 / 1024
    return float("nan")


def random_text(n_words):
    return " ".join(random.choices(WORDS, k=n_words))


def story_instruction(words):
    return (f"Write a sizable, richly detailed novella of at least {words} words about "
            f"{random.choice(STORY_THEMES)}. Include named characters, dialogue and many chapters "
            f"with titles. Do not stop early. (seed {random.random()})")


def count_tokens(m, messages):
    r = http_json(f"http://127.0.0.1:{m['port']}/tokenize",
                  {"model": m["name"], "messages": messages, "add_generation_prompt": True}, timeout=300)
    return r["count"]


def calibrate(m):
    sample = random_text(4000)
    r = http_json(f"http://127.0.0.1:{m['port']}/tokenize",
                  {"model": m["name"], "prompt": sample}, timeout=60)
    return r["count"] / 4000


# ----------------------------------------------------------------- monitor ---

def monitor(models, stats):
    baseline = {k: docker_state(m["container"]) for k, m in models.items()}
    while not stop_event.is_set():
        mem = mem_available_gib()
        stats["min_mem"] = min(stats["min_mem"], mem)
        parts = [f"MemAvailable={mem:5.1f}GiB (min {stats['min_mem']:.1f})"]
        for k, m in models.items():
            st = docker_state(m["container"])
            parts.append(f"{k}:{'ok' if healthy(m['port']) else 'DOWN'} "
                         f"inflight={stats['inflight'][k]} done={stats['done'][k]}")
            b = baseline[k]
            if st and b and (st["restarts"] > b["restarts"] or st["started"] != b["started"]
                             or st["status"] != "running"):
                crash_event.set()
                log(f"!!! CRASH {m['container']}: status={st['status']} exit={st['exit']} "
                    f"oom_killed={st['oom']} restarts={b['restarts']}->{st['restarts']}")
                stats["crashes"].append((datetime.now().isoformat(), k, st))
                tail = subprocess.run(["docker", "logs", "--tail", "60", m["container"]],
                                      capture_output=True, text=True, stderr=subprocess.STDOUT).stdout
                log(f"--- last log lines of {m['container']} ---\n{tail}\n--- end ---")
                baseline[k] = st
        log("  ".join(parts))
        stop_event.wait(MONITOR_INTERVAL)


# ---------------------------------------------------------------- requests ---

def build_request(m, phase):
    if phase == "decode":
        messages = [{"role": "user", "content": story_instruction(DECODE_TOKENS * 3 // 4)}]
        return messages, DECODE_TOKENS
    # context: fill the window. Aim slightly under, then measure exactly.
    target = m["max_len"] - CONTEXT_OUTPUT - 1024
    filler = random_text(int(target / m["tpw"]))
    content = (f"[{random.random()}] Below is a long document. After it, "
               + story_instruction(CONTEXT_OUTPUT * 3 // 4) + "\n\n" + filler)
    messages = [{"role": "user", "content": content}]
    n = count_tokens(m, messages)
    while n > m["max_len"] - CONTEXT_OUTPUT:  # calibration overshot: trim
        filler = filler[: int(len(filler) * 0.97)]
        content = content[: content.index("\n\n") + 2] + filler
        messages = [{"role": "user", "content": content}]
        n = count_tokens(m, messages)
    return messages, m["max_len"] - n - 16  # output uses the rest of the window


def one_request(key, m, phase, stats, writer):
    if crash_event.is_set():
        return "skipped"
    messages, max_tokens = build_request(m, phase)
    payload = {"model": m["name"], "messages": messages, "max_tokens": max_tokens,
               "min_tokens": max_tokens, "ignore_eos": True, "temperature": 0.7}
    stats["inflight"][key] += 1
    t0 = time.time()
    status, ptoks, ctoks, err = "ok", 0, 0, ""
    try:
        r = http_json(f"http://127.0.0.1:{m['port']}/v1/chat/completions", payload, timeout=REQUEST_TIMEOUT)
        ptoks, ctoks = r["usage"]["prompt_tokens"], r["usage"]["completion_tokens"]
    except urllib.error.HTTPError as e:
        status, err = f"http{e.code}", e.read().decode(errors="replace")[:300]
    except Exception as e:
        status, err = "error", repr(e)[:300]
    finally:
        stats["inflight"][key] -= 1
        stats["done"][key] += 1
    dt = time.time() - t0
    with print_lock:
        writer.writerow([datetime.now().isoformat(), phase, key, ptoks, ctoks, f"{dt:.1f}",
                         f"{ctoks / dt:.1f}" if dt else "", status, err])
    log(f"{key} {phase}: prompt={ptoks} out={ctoks} {dt:7.1f}s ({ctoks / dt:5.1f} tok/s) {status} {err[:150]}")
    return status


# -------------------------------------------------------------------- main ---

def resolve_config(arg):
    """Accept the folder relative to the cwd or to this script's directory."""
    for base in (Path.cwd(), HERE):
        d = (base / arg).resolve()
        if (d / "compose.yaml").is_file():
            return d
    configs = sorted(p.parent.name for p in HERE.glob("*/compose.yaml"))
    sys.exit(f"No compose.yaml found in '{arg}'. Available configs: {', '.join(configs) or 'none'}")


def main():
    global CONFIG_DIR, COMPOSE
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    CONFIG_DIR = resolve_config(sys.argv[1])
    COMPOSE = CONFIG_DIR / "compose.yaml"
    log(f"Config: {COMPOSE}")
    models = discover_models()

    log("Waiting for all models to be healthy...")
    deadline = time.time() + 3600
    while not all(healthy(m["port"]) for m in models.values()):
        if time.time() > deadline:
            sys.exit("Models did not become healthy within 60 min")
        time.sleep(5)

    for k, m in models.items():
        m["tpw"] = calibrate(m)
        log(f"{k}: model={m['name']} port={m['port']} max-model-len={m['max_len']} "
            f"max-num-seqs={m['max_seqs']} max-num-batched-tokens={m['batched']} "
            f"gpu-util={m['gpu_util']} -> {QUEUE_FACTOR * m['max_seqs']} concurrent requests")

    out_path = CONFIG_DIR / f"stress-{datetime.now():%Y%m%d-%H%M%S}.csv"
    f = open(out_path, "w", newline="")
    writer = csv.writer(f)
    writer.writerow(["time", "phase", "model", "prompt_tokens", "completion_tokens",
                     "seconds", "tok_per_s", "status", "error"])

    stats = {"min_mem": float("inf"), "crashes": [],
             "inflight": {k: 0 for k in models}, "done": {k: 0 for k in models}}
    threading.Thread(target=monitor, args=(models, stats), daemon=True).start()

    results = []
    workers = sum(QUEUE_FACTOR * m["max_seqs"] for m in models.values())
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for phase in ("decode", "context"):
                if crash_event.is_set():
                    break
                desc = (f"story, {DECODE_TOKENS} forced output tokens" if phase == "decode"
                        else "prompt+output fills the whole context window")
                log(f"=== phase {phase}: {desc}; "
                    + ", ".join(f"{k} x{QUEUE_FACTOR * m['max_seqs']}" for k, m in models.items()) + " ===")
                for k in models:
                    stats["done"][k] = 0
                futs = [pool.submit(one_request, k, m, phase, stats, writer)
                        for k, m in models.items() for _ in range(QUEUE_FACTOR * m["max_seqs"])]
                results += [fu.result() for fu in futs]
                f.flush()
    except KeyboardInterrupt:
        log("Interrupted; in-flight requests are abandoned.")
    finally:
        stop_event.set()
        f.close()

    ok = sum(r == "ok" for r in results)
    print("\n================ SUMMARY ================")
    print(f"requests: {len(results)}  ok: {ok}  failed/skipped: {len(results) - ok}")
    print(f"lowest MemAvailable seen: {stats['min_mem']:.1f} GiB")
    print(f"crashes: {len(stats['crashes'])}")
    for t, k, st in stats["crashes"]:
        print(f"  {t} {k}: exit={st['exit']} oom_killed={st['oom']} restarts={st['restarts']}")
    print(f"per-request log: {out_path}")
    print("also check: journalctl -k --since '2 hours ago' | grep -iE 'oom|Xid'")
    sys.exit(1 if stats["crashes"] else 0)


if __name__ == "__main__":
    main()
