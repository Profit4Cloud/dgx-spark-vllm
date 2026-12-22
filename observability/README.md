# Shared observability

Prometheus, Grafana, Phoenix, node-exporter and dcgm-exporter. For start and stop steps, see the [root README](../README.md).

- `targets/`: active model targets, written by `start.sh` and `stop.sh` (via `scripts/profile.sh`) (git-ignored).
- `grafana/dashboards/`: shared dashboards. `profiles/` holds copies of profile dashboards (git-ignored).
- `grafana/grafana.ini`: disables `kubernetesDashboards`, which showed stale content with file provisioning in Grafana 12.2.
- Volumes are external and set in `.env`, so `down` never deletes data.
