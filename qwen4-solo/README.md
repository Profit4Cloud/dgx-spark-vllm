# qwen4-solo

Qwen4-35B-A3B (NVFP4) on port 8002 with a 1M-token context. For start and stop steps, see the [root README](../README.md).

Runs on a pinned vLLM nightly (2026-12-21, v0.36.0rc1.dev481): v0.35.0 has no Qwen4 support. Switch `image:` in `compose.yaml` to the first release that has it.

Loading takes about 2.5 min. Weights use 24 GiB; the KV cache gets 44.7 GiB (3.78M tokens, 3.6 full 1M contexts at once).
