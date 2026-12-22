#!/usr/bin/env python3
"""Register or unregister a model profile with the shared services.

register:   publish <profile>/targets.yml to Prometheus, copy <profile>/dashboards/*.json
            to Grafana, and point AnythingLLM at the profile's chat model.
unregister: remove the profile's Prometheus targets and, if they are its own, the
            AnythingLLM settings. Dashboards stay for historical queries.

The chat model is the profile's only vLLM service, or the one labelled dgx.chat=true.
Its alias, port, served model name and --max-model-len come from <profile>/compose.yaml
and are written to chat/anythingllm.env; start.sh then recreates AnythingLLM.

Model containers have their own Compose lifecycle: start.sh and stop.sh call this script.

Usage:  ./profile.py register|unregister PROFILE
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGETS_DIR = HERE / "observability" / "targets"
DASHBOARDS_DIR = HERE / "observability" / "grafana" / "dashboards" / "profiles"
CHAT_ENV = HERE / "chat" / "anythingllm.env"
CHAT_LABEL = "dgx.chat"


def publish(dest, write):
    """Write a file atomically: Prometheus and Grafana poll these directories."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            write(f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except BaseException:
        os.unlink(tmp)
        raise


def flag(cmd, name, default=None):
    for i, a in enumerate(cmd):
        if a == name and i + 1 < len(cmd):
            return cmd[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def chat_model(profile_dir):
    # `docker compose config` resolves anchors and variables.
    out = subprocess.run(["docker", "compose", "-f", str(profile_dir / "compose.yaml"),
                          "config", "--format", "json"],
                         capture_output=True, text=True, check=True).stdout
    vllm = {}
    for name, svc in json.loads(out)["services"].items():
        entry = svc.get("entrypoint") or []
        cmd = [str(c) for c in svc.get("command") or []]
        if "vllm" in entry and "serve" in entry + cmd:
            vllm[name] = (svc, entry + cmd, cmd)

    labelled = [n for n, (svc, _, _) in vllm.items()
                if (svc.get("labels") or {}).get(CHAT_LABEL) == "true"]
    if len(vllm) == 1:
        name = next(iter(vllm))
    elif len(labelled) == 1:
        name = labelled[0]
    else:
        sys.exit(f"{profile_dir.name}: label exactly one vLLM service with {CHAT_LABEL}=true")

    svc, full, cmd = vllm[name]
    aliases = (svc.get("networks", {}).get("default") or {}).get("aliases") or [name]
    model_path = cmd[0] if cmd and not cmd[0].startswith("-") else flag(full, "--model")
    max_len = flag(full, "--max-model-len")
    if max_len is None:
        sys.exit(f"{profile_dir.name}/{name}: --max-model-len is not set")
    return {
        "url": f"http://{aliases[0]}:{flag(full, '--port', '8000')}/v1",
        "model": flag(full, "--served-model-name", model_path),
        "max_len": max_len,
    }


def chat_env_owner():
    try:
        m = re.search(r"^# profile=(.+)$", CHAT_ENV.read_text(), re.M)
    except FileNotFoundError:
        return None
    return m.group(1) if m else None


def register(profile, profile_dir):
    targets = profile_dir / "targets.yml"
    if not targets.is_file():
        sys.exit(f"Missing target definitions: {targets}")
    chat = chat_model(profile_dir)

    for dashboard in sorted((profile_dir / "dashboards").glob("*.json")):
        publish(DASHBOARDS_DIR / profile / dashboard.name,
                lambda f, d=dashboard: f.write(d.read_text()))

    publish(CHAT_ENV, lambda f: f.write(
        f"# Written by profile.py register; do not edit.\n"
        f"# profile={profile}\n"
        f"GENERIC_OPEN_AI_BASE_PATH={chat['url']}\n"
        f"GENERIC_OPEN_AI_MODEL_PREF={chat['model']}\n"
        f"GENERIC_OPEN_AI_MODEL_TOKEN_LIMIT={chat['max_len']}\n"))

    # Targets last: once Prometheus sees them, everything else is in place.
    publish(TARGETS_DIR / f"{profile}.yml", lambda f: f.write(targets.read_text()))
    print(f"Registered {profile}; Prometheus discovers targets automatically. "
          f"AnythingLLM model: {chat['model']} ({chat['max_len']} tokens).")


def unregister(profile):
    (TARGETS_DIR / f"{profile}.yml").unlink(missing_ok=True)
    if chat_env_owner() == profile:
        CHAT_ENV.unlink()
    # Keep dashboards available for historical queries after a profile stops.
    print(f"Unregistered {profile}; dashboards and historical data retained.")


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("register", "unregister"):
        sys.exit(f"Usage: {sys.argv[0]} register|unregister PROFILE")
    action, profile = sys.argv[1], sys.argv[2].rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", profile):
        sys.exit(f"Invalid profile name: {profile}")
    if action == "register":
        register(profile, HERE / profile)
    else:
        unregister(profile)


if __name__ == "__main__":
    main()
