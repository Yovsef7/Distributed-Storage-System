# REST API reference

Runtime OpenAPI and interactive Swagger: `/openapi.json` and `/docs` on every service. All services additionally expose `GET /health`, `GET /ready` and `GET /metrics`.

JSON success: `{ "success":true,"data":{},"meta":{"service":"metadata","request_id":"uuid"}}`.
JSON errors: `{ "success":false,"error":{"code":"FILE_NOT_FOUND","message":"FILE_NOT_FOUND","details":{}},"meta":{"service":"metadata","request_id":"uuid"}}`.

Binary `GET /objects/{cid}` and `GET /files/{fid}/download` return raw octets on success; `/metrics` returns Prometheus exposition text. Errors retain JSON. `POST /files` accepts multipart field `file`; `PUT /objects/{cid}` accepts raw octets with `x-chunk-hash` (SHA-256 hex). File limit 50 MiB, chunk size 1 MiB, default factor 2. Metadata file routes require `Authorization: Bearer <access_token>`. Internal routes require `x-internal-key`; this includes registry, replication, storage and metadata chunk APIs. Endpoints using dictionary bodies are documented explicitly below because Swagger cannot infer their fields automatically.

| Method | Route | Body / parameters | Result |
|---|---|---|---|
| POST | /auth/register | name, email, password (8+ chars) | user_id, token, refresh_token |
| POST | /auth/login | email, password | same |
| POST | /auth/refresh | refresh_token | rotated tokens |
| GET | /auth/verify | Bearer JWT | user_id, role |
| POST | /files | multipart file | file_id, chunks, replication_factor, status |
| GET | /files | Bearer JWT | owner's files |
| GET | /files/{fid} | Bearer JWT | file, chunks, replica locations |
| GET | /files/{fid}/download | Bearer JWT | binary file |
| DELETE | /files/{fid} | Bearer JWT | empty object |
| GET | /chunks | optional node_id | available chunks and replicas |
| GET | /chunks/{cid}/replicas | internal key | replica locations |
| PUT | /chunks/{cid}/replicas | add, remove (either optional) | empty object |
| PUT | /objects/{cid} | binary + hash header | chunk_id, hash |
| GET | /objects/{cid} | internal key | binary + hash header |
| DELETE | /objects/{cid} | internal key | empty object |
| POST | /chaos/latency | value in milliseconds (0–5000) | active rule |
| POST | /chaos/error-rate | value probability (0–1) | active rule |
| DELETE | /chaos | internal key | clear rules |
| POST | /nodes/register | id, name, base_url, used_bytes | empty object |
| POST | /nodes/{nid}/heartbeat | used_bytes | empty object |
| GET | /nodes | status=UP (default), DOWN or ALL | node list |
| POST | /replication/plan | chunk_id, size | target_nodes |
| POST | /replication/node-down | node_id | repair results |
| GET | /replication/tasks | internal key | task history |
| POST | /integrity/check | internal key | per-replica integrity result |

Examples (PowerShell):

```powershell
$u = Invoke-RestMethod -Method Post -Uri http://localhost:8001/auth/register -ContentType application/json -Body '{"name":"Student","email":"student@example.invalid","password":"StrongPass123"}'
$t = $u.data.token
curl.exe -H "Authorization: Bearer $t" -F "file=@demo.bin" http://localhost:8002/files
```

IDs are UUID strings rather than integers in the specification examples. Internal calls use the shared demo key for authentication; production requires per-service identities and encrypted transport. HTTP codes: 400 invalid input, 401 missing/invalid auth, 403 missing internal key, 404 absent resource, 409 duplicate/conflicting state, 413 oversized input, 422 hash/validation failure, 503 unavailable dependency/chaos/failure.
