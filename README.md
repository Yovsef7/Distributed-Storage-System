# CloudStore — CSE474 Distributed Systems

An individual, educational distributed file-storage prototype implementing the five services in the project specification. REST-only interactions; failure events are REST callbacks, not a message broker. Python/FastAPI, SQLAlchemy, PostgreSQL, SQLite, Docker, Kubernetes, Prometheus, Grafana and GitHub Actions.

## Quick start (Windows PowerShell)

Install Docker Desktop with Linux containers and WSL2, Python 3.12, Git, kubectl and Minikube. Start Docker Desktop. Open PowerShell in the extracted `CloudStore` folder.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
docker compose up -d --build
docker compose ps
.\.venv\Scripts\python.exe scripts/smoke.py
```

Open Auth Swagger at http://localhost:8001/docs and Metadata Swagger at http://localhost:8002/docs. Grafana: http://localhost:3000 (initial login `admin` / `admin`, change on first login). Prometheus: http://localhost:9090. The dashboard is named **CloudStore Operations**. Compose is a convenience environment, not the required 11-pod Kubernetes deployment.

## Kubernetes (required final demonstration)

Stop Compose to free memory (`docker compose down`, without `-v` to preserve data). In PowerShell:

```powershell
minikube start --driver=docker --cpus=4 --memory=5500
docker build -t cloudstore:local .
minikube image load cloudstore:local
```

Run the following in Git Bash from the same folder (or WSL with access to the same Docker and Minikube context):

```bash
bash scripts/deploy.sh
kubectl -n cloudstore get pods,pvc,svc
```

Open separate PowerShell windows:

```powershell
kubectl -n cloudstore port-forward svc/auth 8001:8000
kubectl -n cloudstore port-forward svc/metadata 8002:8000
kubectl -n cloudstore port-forward svc/grafana 3000:3000
kubectl -n cloudstore port-forward svc/prometheus 9090:9090
```

Each command blocks while forwarding; do not stop the windows while demonstrating. Run `scripts/smoke.py` again in another window. See [demo guide](docs/DEMO.md) for failure, re-replication, readiness, scaling and chaos. Use `minikube stop` to stop the cluster without deleting its state. Resource demand may require more memory than 5.5 GB depending on Docker overhead.

## Repository and submission

- `app/main.py`: five independently launched REST service roles using a shared implementation module; only the selected role's routes, DB schema and background task are activated.
- `compose.yaml`, `Dockerfile`: local deployment; separate database for each service, each storage node has its own SQLite DB and volume.
- `k8s/<service>/`: deployment/StatefulSet, service, config map, secret and service-owned DB manifests. Four non-storage deployments start with two replicas each, storage has three StatefulSet pods with PVCs.
- `monitoring/`, `k8s/monitoring.yaml`: Prometheus scrape configuration and Grafana dashboard provisioning.
- `tests/`, `test-results.txt`: actual local test output.
- `.github/workflows/ci.yml`: lint, unit/integration tests, build, GHCR push, Minikube staging deployment, smoke test, rollback and release tag.
- `docs/DESIGN.md`: ERDs, five sequence diagrams, system architecture, collaboration and deployment diagrams; Mermaid diagrams render on GitHub.
- `docs/API.md`: endpoints, examples, response conventions and security.
- `docs/DEMO.md`: presentation/demo commands and evidence checklist.
- `docs/VALIDATION.md`: validated behavior, outstanding checks and limitations.

Create a private or public GitHub repository per your university rules. Do not commit real secrets. Push the files to branch `main`. Enable Actions; allow the workflow to publish packages and tags. For a real rollback to a previous version, set repository Actions variable `PREVIOUS_IMAGE` to the full previous immutable GHCR image tag (accessible to the workflow). First deployment has no previous release, so the workflow removes failed ephemeral staging instead. See `scripts/rollback.sh` for rollback on an existing cluster.

## Demo credentials and boundaries

The committed keys/passwords are intentionally disposable local-demo values. Replace them consistently before any non-local deployment. Do not expose the internal service ports or Grafana to the public internet. Only Auth and Metadata are end-user API entry points. The binary upload/download interfaces and Prometheus metrics use their appropriate non-JSON content types; JSON API responses use the required envelope.

This is not a production-ready service: no external TLS ingress, distributed transaction protocol, multi-zone DB failover, or garbage collector for all orphaned chunks. The tested failure model is one storage node unavailable while two survive. See validation report for precise test scope.
