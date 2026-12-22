#!/usr/bin/env bash
set -euo pipefail
ns=${NAMESPACE:-cloudstore}
if [[ $# -eq 1 ]]; then
  for s in auth metadata registry replication; do kubectl -n "$ns" set image deployment/$s "$s=$1"; done
  kubectl -n "$ns" set image statefulset/storage "storage=$1"
else
  for s in auth metadata registry replication; do kubectl -n "$ns" rollout undo deployment/$s; done
  kubectl -n "$ns" rollout undo statefulset/storage
fi
for s in auth metadata registry replication; do kubectl -n "$ns" rollout status deployment/$s --timeout=300s; done
kubectl -n "$ns" rollout status statefulset/storage --timeout=300s
