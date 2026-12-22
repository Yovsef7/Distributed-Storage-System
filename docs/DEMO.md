# Final demonstration guide (Kubernetes)

Run the deployment and port-forwards in README first. Commands below use PowerShell. Save genuine screenshots of each result; no generated/fake screenshots are supplied.

## 1. Upload a file and show distribution

```powershell
py -3.12 -c "import os;open('demo.bin','wb').write(os.urandom(8388608))"
$email = "student-$([guid]::NewGuid())@example.invalid"
$u = Invoke-RestMethod -Method Post -Uri http://localhost:8001/auth/register -ContentType application/json -Body (@{name='Student';email=$email;password='StrongPass123'} | ConvertTo-Json)
$t = $u.data.token
$f = curl.exe -s -H "Authorization: Bearer $t" -F "file=@demo.bin" http://localhost:8002/files | ConvertFrom-Json
$id = $f.data.file_id
$f | ConvertTo-Json -Depth 8
$h = @{Authorization="Bearer $t"}
$detail = Invoke-RestMethod -Uri "http://localhost:8002/files/$id" -Headers $h
$detail.data.chunks | ConvertTo-Json -Depth 8
kubectl -n cloudstore get pods,pvc
```
Expect eight chunks and two locations per chunk. Placement is hash-based; with eight chunks it is likely, but not guaranteed, that all three nodes appear. If necessary upload another file until all three appear. Confirm byte integrity:

```powershell
curl.exe -s -H "Authorization: Bearer $t" "http://localhost:8002/files/$id/download" -o downloaded.bin
Get-FileHash demo.bin,downloaded.bin
```

## 2. Node failure and automatic recovery

To guarantee a node stays absent long enough for the 15-second heartbeat threshold, temporarily scale the StatefulSet down from 3 to 2 (storage-2 goes away). Ensure the uploaded file actually has chunks on storage-2 before continuing.

```powershell
kubectl -n cloudstore scale statefulset/storage --replicas=2
kubectl -n cloudstore get pods -w
```
In a separate shell port-forward Registry and Replication:

```powershell
kubectl -n cloudstore port-forward svc/registry 8003:8000
kubectl -n cloudstore port-forward svc/replication 8004:8000
```
In the main shell:

```powershell
$internal = @{'x-internal-key'='demo-internal-key-change-me'}
Invoke-RestMethod 'http://localhost:8003/nodes?status=ALL' -Headers $internal | ConvertTo-Json -Depth 8
Invoke-RestMethod 'http://localhost:8004/replication/tasks' -Headers $internal | ConvertTo-Json -Depth 8
(Invoke-RestMethod -Uri "http://localhost:8002/files/$id" -Headers $h).data.chunks | ConvertTo-Json -Depth 8
curl.exe -s -H "Authorization: Bearer $t" "http://localhost:8002/files/$id/download" -o recovered.bin
Get-FileHash demo.bin,recovered.bin
```
Repeat until repair tasks are DONE and every chunk has two healthy locations. Registry scans and copying add time beyond the timeout; do not claim repair at exactly 15 seconds. Open Grafana to display repairs. Restore the third node:

```powershell
kubectl -n cloudstore scale statefulset/storage --replicas=3
kubectl -n cloudstore rollout status statefulset/storage
```

## 3. Chaos injection and metrics

Port-forward an active node separately:

```powershell
kubectl -n cloudstore port-forward pod/storage-0 8010:8000
```

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8010/chaos/latency -Headers $internal -ContentType application/json -Body '{"value":750}'
Invoke-RestMethod -Method Post -Uri http://localhost:8010/chaos/error-rate -Headers $internal -ContentType application/json -Body '{"value":1}'
1..5 | ForEach-Object { curl.exe -s -H "Authorization: Bearer $t" "http://localhost:8002/files/$id/download" -o chaos-$_.bin }
Invoke-RestMethod -Method Delete -Uri http://localhost:8010/chaos -Headers $internal
```
Grafana: requests, errors, p95 latency and repair count. Latency and error are only applied to storage object operations, not health/heartbeat. Download tries alternate replicas. For clearer latency demonstration, test latency first, then add errors.

## 4. Kubernetes auto-restart, readiness and scaling

```powershell
kubectl -n cloudstore delete pod storage-2
kubectl -n cloudstore get pods -w
```
StatefulSet recreates the pod with the same PVC. A fast restart may not trigger DOWN, which is why the longer scale-down test above is separate.

```powershell
$p = kubectl -n cloudstore get pod -l app=metadata -o jsonpath='{.items[0].metadata.name}'
kubectl -n cloudstore exec $p -- touch /data/not-ready
kubectl -n cloudstore get pods -l app=metadata
kubectl -n cloudstore get endpointslices -l kubernetes.io/service-name=metadata -o yaml
kubectl -n cloudstore exec $p -- rm /data/not-ready
kubectl -n cloudstore scale deployment/metadata --replicas=3
kubectl -n cloudstore rollout status deployment/metadata
kubectl -n cloudstore scale deployment/metadata --replicas=2
```
Show the unready endpoint marked ready=false, and that the other pod serves traffic. Show scale 2→3→2. Check integrity with `Invoke-RestMethod -Method Post -Uri http://localhost:8004/integrity/check -Headers $internal`.

## 5. CI/CD and screenshots

Push to GitHub main, open Actions → CloudStore CI-CD and show real run stages and release tag. GHCR package shows immutable commit image. If you have a prior image, configure PREVIOUS_IMAGE and demonstrate rollback on staging. Save screenshots of: pods/PVCs, upload and locations, hashes, DOWN node, completed tasks, recovered locations, Grafana graphs, chaos rule, auto-restart, readiness, scaling, CI run and release. Do not submit unexecuted stages as verified.
