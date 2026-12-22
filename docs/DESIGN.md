# System design

## Design choices and data ownership

Each runtime service exposes only its own routes and connects only to its owned DB. Replicas of one logical service share that service's PostgreSQL database; no different service accesses it. Storage pods own separate SQLite databases and bytes on individual PVCs. UUID text identifiers permit independent ID creation; times are UTC Unix seconds. The following diagrams describe the implementation, including its REST failure event.

### Auth ERD
```mermaid
erDiagram
 USERS ||--o{ REFRESH_TOKENS : owns
 USERS { string id PK
 string name
 string email UK
 string password_hash
 string role
 double created_at }
 REFRESH_TOKENS { string id PK
 string user_id FK
 string token_hash UK
 double expires_at }
```
Email and refresh-token hash have unique indexes. Passwords are salted PBKDF2-SHA256 hashes; refresh tokens are hashed and consumed on refresh. Access JWT expires after 15 minutes, refresh after 7 days. No cross-service FK. Expired refresh rows are retained until maintenance.

### Metadata ERD
```mermaid
erDiagram
 FILES ||--o{ CHUNKS : contains
 CHUNKS ||--o{ CHUNK_LOCATIONS : replicated_at
 FILES { string id PK
 string owner_id
 string filename
 bigint size
 string status
 double created_at }
 CHUNKS { string id PK
 string file_id FK
 int chunk_no
 string hash
 bigint size }
 CHUNK_LOCATIONS { string id PK
 string chunk_id FK
 string node_id }
```
Unique `(file_id,chunk_no)` and `(chunk_id,node_id)`; indexes on owner and node. Owner and node IDs are external references, verified via REST. Lifecycle: UPLOADING → AVAILABLE or FAILED; AVAILABLE → DELETING → removed. Failed uploads attempt compensation; explicit deletion removes listed objects and rows. Download checks owner, order and SHA-256.

### Storage ERD (per instance)
```mermaid
erDiagram
 OBJECTS { string chunk_id PK
 string path
 bigint size
 string hash }
 CHAOS_RULES { string id PK
 string type UK
 double value
 int enabled }
```
These tables are independent. Object bytes are written to a temporary file and renamed into place. SHA-256 validated on PUT and GET. DELETE is idempotent. Chaos rules are upserted or cleared and stored on the node's volume.

### Registry ERD
```mermaid
erDiagram
 NODES { string id PK
 string name
 string base_url
 double last_seen
 string status
 bigint used_bytes }
```
Node ID primary index. Register upserts identity and address; heartbeat marks UP and records last-seen. A scan marks stale nodes DOWN and retries REST notification while they remain DOWN. Node records persist for discovery and diagnosis.

### Replication ERD
```mermaid
erDiagram
 REPLICATION_POLICIES { string id PK
 int default_factor }
 REPLICATION_TASKS { string id PK
 string chunk_id
 string source_node
 string target_node
 string status
 int attempts
 double created_at }
```
Independent tables; unique `(chunk_id,target_node)` prevents duplicate task rows. Default factor 2. Task lifecycle RUNNING → DONE/FAILED, with retries on repeated DOWN notifications. PostgreSQL advisory lock serializes repair across the two replicas. Source and target node identifiers refer to Registry, chunk identifiers refer to Metadata via REST.

## Five sequence diagrams

### 1. Auth
```mermaid
sequenceDiagram
 actor U as User
 participant A as Auth
 participant D as Auth DB
 U->>A: POST /auth/register
 A->>D: Insert unique user and password hash
 A->>D: Store hashed refresh token
 A-->>U: JWT and refresh token
 U->>A: GET /auth/verify (Bearer)
 A-->>U: User ID and role
```
### 2. Metadata
```mermaid
sequenceDiagram
 actor U as User
 participant M as Metadata
 participant A as Auth
 participant R as Replication
 participant S as Storage Nodes
 participant D as Metadata DB
 U->>M: POST /files (multipart)
 M->>A: Verify JWT
 M->>D: Create UPLOADING file
 loop Each 1 MiB chunk
 M->>M: Compute SHA-256
 M->>R: POST /replication/plan
 R-->>M: Two target IDs
 M->>S: PUT bytes to both targets
 M->>D: Record chunk and locations
 end
 M->>D: Mark AVAILABLE
 M-->>U: File ID and chunk count
 U->>M: GET /files/id/download
 M->>S: GET healthy replica for each chunk
 M-->>U: Reassembled bytes
```
### 3. Storage Node
```mermaid
sequenceDiagram
 participant N as Storage Node
 participant G as Registry
 participant D as Local DB and volume
 participant M as Metadata
 N->>G: POST /nodes/register
 loop Every 5 seconds
 N->>G: POST /nodes/id/heartbeat
 end
 M->>N: PUT /objects/chunk_id + hash
 N->>N: Apply chaos rule and verify hash
 N->>D: Atomic byte rename and DB upsert
 N-->>M: Success
 M->>N: GET /objects/chunk_id
 N->>D: Read bytes and hash
 N-->>M: Verified bytes
```
### 4. Node Registry
```mermaid
sequenceDiagram
 participant S as Storage
 participant G as Registry
 participant D as Registry DB
 participant R as Replication
 S->>G: Register
 G->>D: Upsert UP
 S->>G: Heartbeat
 G->>D: Update last_seen
 Note over S,G: Heartbeat stops
 G->>D: Mark DOWN after 15 seconds
 loop While DOWN
 G->>R: POST /replication/node-down
 R-->>G: Repair results
 end
```
### 5. Replication
```mermaid
sequenceDiagram
 participant G as Registry
 participant R as Replication
 participant M as Metadata
 participant S as Surviving replica
 participant T as Target node
 participant D as Replication DB
 G->>R: Node DOWN event (REST)
 R->>G: GET UP nodes
 R->>M: GET affected chunks
 R->>D: Upsert RUNNING task
 R->>S: GET chunk bytes
 R->>R: Check SHA-256
 R->>T: PUT bytes and hash
 R->>M: Add target and remove failed location
 R->>D: Mark DONE (or FAILED for retry)
```
## Architecture diagram (REST event-driven failure notification)
```mermaid
flowchart TD
 U[Client] -->|login/register| A[Auth Service]
 U -->|file API + JWT| M[Metadata Service]
 M -->|verify| A
 M -->|plan| R[Replication Service]
 M -->|discover nodes| G[Node Registry]
 M -->|PUT/GET/DELETE bytes| S[Storage Nodes 0,1,2]
 S -->|heartbeat| G
 G ==>|DOWN event via REST| R
 R -->|discover UP nodes| G
 R -->|copy bytes| S
 R -->|update locations| M
 A --> AD[(Auth DB)]
 M --> MD[(Metadata DB)]
 G --> GD[(Registry DB)]
 R --> RD[(Replication DB)]
 S --> SD[(Independent volumes and SQLite DBs)]
 P[Prometheus] -. scrape .-> A & M & G & R & S
 F[Grafana] --> P
 H[HDFS / Google File System: chunk replicas and metadata separation] -. design analogy .-> M
 C[Amazon S3: object storage interface and durability goal] -. design analogy .-> S
```
Real-world design analogies are conceptual, not claims that these systems use the same implementation: HDFS architecture https://hadoop.apache.org/docs/stable/hadoop-project-dist/hadoop-hdfs/HdfsDesign.html ; Amazon S3 user guide https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html . REST callbacks reconcile the specification's event-driven diagram with its REST-only constraint.

## Collaboration diagram — file upload with replication
```mermaid
flowchart LR
 U[Client] -->|1. Upload| M[Metadata]
 M -->|2. Verify| A[Auth]
 M -->|3. Ask placement| R[Replication]
 R -->|4. Get healthy nodes| G[Registry]
 R -->|5. Return two targets| M
 M -->|6a. PUT chunk| S0[Storage 0]
 M -->|6b. PUT chunk| S1[Storage 1]
 M -->|7. Record locations| D[(Metadata DB)]
 M -->|8. File ID, AVAILABLE| U
```
The two placement targets are an example; placement rotates deterministically based on chunk ID and the healthy node list.

## Deployment diagram
```mermaid
flowchart TB
 subgraph K[Minikube namespace cloudstore]
 A[Auth ClusterIP → 2 pods] --> AD[(Auth PostgreSQL StatefulSet + PVC)]
 M[Metadata ClusterIP → 2 pods] --> MD[(Metadata PostgreSQL StatefulSet + PVC)]
 G[Registry ClusterIP → 2 pods] --> GD[(Registry PostgreSQL StatefulSet + PVC)]
 R[Replication ClusterIP → 2 pods] --> RD[(Replication PostgreSQL StatefulSet + PVC)]
 H[Storage headless ClusterIP Service]
 H --> S0[storage-0] & S1[storage-1] & S2[storage-2]
 S0 --> V0[(PVC 0 + SQLite)]
 S1 --> V1[(PVC 1 + SQLite)]
 S2 --> V2[(PVC 2 + SQLite)]
 CM[ConfigMaps and Secrets] -. env .-> A & M & G & R & S0 & S1 & S2
 P[Prometheus] -. per-pod DNS scrape .-> A & M & G & R & H
 F[Grafana] --> P
 end
 U[Client via port-forward] --> A & M
```
11 application pods + 4 database pods + 2 monitoring pods (17 total at baseline); each app has liveness, readiness and startup probes. Storage StatefulSet uses stable names and per-pod PVCs; other application pods are stateless. DB instances are single-node for the educational deployment, not HA.
