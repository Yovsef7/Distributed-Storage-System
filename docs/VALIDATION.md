# Validation and outstanding work

## Actually executed in the development environment

`python -m pytest -q tests` — see `test-results.txt` for the real captured output. The integration fixture launches seven independent Uvicorn processes (four non-storage services and three storage nodes), with separate temporary SQLite DBs, real localhost HTTP calls and a shortened heartbeat timeout. It exercises registration, login, verification, refresh, 16-chunk upload with two replicas, byte-identical download, termination of an actual storage process, automatic repair, byte-identical recovery, injected 100% object error on a surviving node, fallback download, clearing chaos, integrity check and deletion. Three unit tests cover hashing, password salting and UUIDs. The integration test is one end-to-end test case, not 16 separate test cases.

## Prepared but not executed here

Docker and Minikube/kubectl are absent from the development environment. Docker image build, PostgreSQL-backed deployment, Kubernetes rollouts/probes/scaling, PVC persistence, Prometheus/Grafana dashboards, GHCR push, GitHub Actions and rollback have not been executed or verified here. No GitHub repository was created or pushed. Run the README and demo guide on your machine, and capture authentic evidence before submission. The CI workflow is intended to exercise the actual PostgreSQL/Kubernetes path in staging.

## Known limitations and decisions

- Shared code module with role-specific APIs, independent runtime processes and service-owned databases; not five completely separate code repositories/images. The project does not prescribe a language; Python was selected for simplicity.
- PostgreSQL DB per non-storage logical service is a single instance. Storage node SQLite is independent per pod. DB replicas/HA and multi-site durability are outside this prototype.
- Registry DOWN events are REST callbacks, periodically retried while the node remains DOWN. No durable event broker; short failures below threshold are not repaired. Recovery assumes at least one valid source and enough healthy targets.
- Failed upload attempts compensate best-effort. Crashes and returning nodes can leave orphaned bytes; there is no background garbage collection. Concurrent upload/delete/recovery edge cases are not fully transactional across services. Long outages may block delete until the target becomes reachable. Integrity check detects problems but does not itself initiate a repair unless a node-down event happens.
- Demo secrets are static; replace before external use. No public ingress, TLS, network policies or production-grade operational security. Access JWTs expire; refresh uses rotation. No user-facing admin UI, as not required.
- JSON response format applies to JSON APIs; download/chunk read and metrics necessarily return non-JSON payloads. IDs are UUID strings. Chaos latency uses milliseconds and error rate is 0–1. Default chunk 1 MiB; max file 50 MiB.
- Download buffers up to the configured file limit; not a large-object streaming implementation. Prometheus process counters reset on restart. Local tests use accelerated timeouts and SQLite, so do not prove PostgreSQL concurrency or default 15-second timing.
- Rollback on a previous release requires its immutable image tag configured in GitHub. On first run there is no previous image. Staging is ephemeral on hosted runners.
