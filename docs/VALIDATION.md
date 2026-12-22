# Validation and outstanding work

## Actually executed in the development environment

`python -m pytest -q tests` — see `test-results.txt` for the real captured output. The integration fixture launches seven independent Uvicorn processes (four non-storage services and three storage nodes), with separate temporary SQLite DBs, real localhost HTTP calls and a shortened heartbeat timeout. It exercises registration, login, verification, refresh, 16-chunk upload with two replicas, byte-identical download, termination of an actual storage process, automatic repair, byte-identical recovery, injected 100% object error on a surviving node, fallback download, clearing chaos, integrity check and deletion. Three unit tests cover hashing, password salting and UUIDs. The integration test is one end-to-end test case, not 16 separate test cases.

## Deployment and operational validation — 22 December 2026

The following results are based on captured operator terminal output and GitHub Actions screenshots from the Windows/Minikube demonstration, rather than a new independent execution.

| Test | Observed result |
|---|---|
| Docker Compose | All 13 containers running before switching to Minikube. |
| Kubernetes deployment | 17/17 pods running; seven 1 GiB PVCs bound. |
| Prometheus and Grafana | 11/11 scrape targets UP; dashboard showed request, latency and error activity. |
| Smoke test | Registration, three-chunk upload, byte-identical download and deletion passed. |
| Distributed storage | 8 MiB file split into eight 1 MiB chunks, replication factor two, distributed across three nodes. |
| Node failure and repair | Storage scaled from three to two; registry marked storage-2 DOWN; five repair tasks completed on first attempt; all eight chunks restored to two replicas. |
| Recovery integrity | Original, downloaded and recovered files had identical SHA-256 hashes. |
| Chaos latency | 750 ms injected on storage-0; five downloads averaged approximately 5.01 seconds; no baseline timing recorded. |
| Chaos errors | Error rate 1.0 on storage-0; five downloads succeeded with matching SHA-256 hashes. |
| Self-healing | Deleted storage-2 was recreated with a different UID; its PVC remained bound. |
| Readiness | One metadata pod became unready and its endpoint was marked ready=false; service readiness returned HTTP 200 through the healthy replica; both pods subsequently became ready. |
| Horizontal scaling | Metadata scaled from two to three ready replicas and back to two. |
| Local rollback | Invalid image produced ImagePullBackOff; rollback script restored cloudstore:local; all 17 pods running and post-rollback smoke test passed. |
| CI/CD and GHCR | GitHub Actions runs #4 and #5 succeeded; #5 completed in 3m 39s (commit c2f4865). |
| Automatic rollback | Manual failure simulation produced ImagePullBackOff and intentional exit 1; rollback step succeeded in 38 seconds. Overall run failed as designed. Expanded rollback logs were not supplied for independent confirmation of the final smoke-test output. |

SHA-256 for the 8 MiB demonstration file:

`8DB950B7C940192B5DC494D303FB1B59AD92A742412012B0B6A138BA369A5577`

Repository: https://github.com/Yovsef7/Distributed-Storage-System (private; reviewer access required).

Stable release used for rollback configuration: `release-cc33b47fdf00`.

## Evidence and remaining checks

Retain the terminal outputs and GitHub Actions screenshots separately with the submission. Capture the expanded automatic rollback logs, including the post-rollback smoke test, and verify the Grafana repair metric if required. Review demo credentials before sharing or external deployment. The single-node Minikube demonstration does not establish physical host failure tolerance or production database high availability.

## Known limitations and decisions

- Shared code module with role-specific APIs, independent runtime processes and service-owned databases; not five completely separate code repositories/images. The project does not prescribe a language; Python was selected for simplicity.
- PostgreSQL DB per non-storage logical service is a single instance. Storage node SQLite is independent per pod. DB replicas/HA and multi-site durability are outside this prototype.
- Registry DOWN events are REST callbacks, periodically retried while the node remains DOWN. No durable event broker; short failures below threshold are not repaired. Recovery assumes at least one valid source and enough healthy targets.
- Failed upload attempts compensate best-effort. Crashes and returning nodes can leave orphaned bytes; there is no background garbage collection. Concurrent upload/delete/recovery edge cases are not fully transactional across services. Long outages may block delete until the target becomes reachable. Integrity check detects problems but does not itself initiate a repair unless a node-down event happens.
- Demo secrets are static; replace before external use. No public ingress, TLS, network policies or production-grade operational security. Access JWTs expire; refresh uses rotation. No user-facing admin UI, as not required.
- JSON response format applies to JSON APIs; download/chunk read and metrics necessarily return non-JSON payloads. IDs are UUID strings. Chaos latency uses milliseconds and error rate is 0–1. Default chunk 1 MiB; max file 50 MiB.
- Download buffers up to the configured file limit; not a large-object streaming implementation. Prometheus process counters reset on restart. Local tests use accelerated timeouts and SQLite, so do not prove PostgreSQL concurrency or default 15-second timing.
- Rollback on a previous release requires its immutable image tag configured in GitHub. On first run there is no previous image. Staging is ephemeral on hosted runners.
