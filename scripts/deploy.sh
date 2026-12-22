#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
ns=${NAMESPACE:-cloudstore}
kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f -
for s in auth metadata registry replication storage; do kubectl -n "$ns" apply -f "k8s/$s"; done
for s in auth metadata registry replication; do
  kubectl -n "$ns" apply -f - <<YAML
apiVersion: v1
kind: Service
metadata:
  name: $s-metrics
spec:
  clusterIP: None
  selector:
    app: $s
  ports:
  - port: 8000
YAML
done
kubectl -n "$ns" create configmap prometheus-config --from-literal=prometheus.yml='global: {scrape_interval: 5s}
scrape_configs:
- job_name: cloudstore
  dns_sd_configs:
  - names: [auth-metrics, metadata-metrics, registry-metrics, replication-metrics, storage]
    type: A
    port: 8000' --dry-run=client -o yaml | kubectl -n "$ns" apply -f -
kubectl -n "$ns" create configmap grafana-datasource --from-file=monitoring/grafana/datasources/default.yml --dry-run=client -o yaml | kubectl -n "$ns" apply -f -
kubectl -n "$ns" create configmap grafana-dashboard --from-file=monitoring/grafana/dashboards/ --dry-run=client -o yaml | kubectl -n "$ns" apply -f -
kubectl -n "$ns" apply -f k8s/monitoring.yaml
if [[ -n "${IMAGE:-}" ]]; then
  for s in auth metadata registry replication; do kubectl -n "$ns" set image deployment/$s "$s=$IMAGE"; done
  kubectl -n "$ns" set image statefulset/storage "storage=$IMAGE"
fi
for s in auth metadata registry replication; do kubectl -n "$ns" rollout status deployment/$s --timeout=300s; done
kubectl -n "$ns" rollout status statefulset/storage --timeout=300s
