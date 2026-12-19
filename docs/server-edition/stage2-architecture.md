# File Atlas Server Edition — Stage 2 architecture

**Stage 2:** File Atlas moves from one server to a cluster: GPU servers for the AI models, CPU servers for reading
files, and several copies of the app behind a load balancer. It is built after the stage 1 pilot
([stage1-plan.md](stage1-plan.md)) and reuses stage 1's code: stage 2 is mostly new machines, Kubernetes and
configuration, not a rewrite.

Nothing in this document is built in stage 1. Section 7 lists what stage 1 must leave in place so this works.

---

## 1. Goals

**Must do**
- Serve an organisation-sized user base (target: ONGC scale, hundreds to thousands of accounts).
- Keep live use fast while bulk loads run: a 50,000-file upload must not slow anyone's questions.
- Scale each kind of work on its own: more chat copies for more users, more readers and embedding copies for more
  documents.
- Survive the loss of one machine without the service going down.
- Stay fully on-prem: no data or model calls leave the organisation's network.

**Not goals**
- A separate service for every feature (search, access, sorting…). See section 2.
- Cloud bursting. Possible later, but not assumed.

## 2. How the system is split

Rule: **split wherever the hardware, the scaling or the failure differs, and nowhere else.**

| Split? | Part | Why |
|---|---|---|
| Yes, one service per model | Chat LLM, embeddings, vision, speech | Different GPU needs and load patterns; each scales on its own |
| Yes | Ingest workers (extract text, OCR, chunk) | CPU-heavy, scale with document volume, not users |
| Yes | API service (search, Ask AI, access, audit) | Stateless, scales with users; runs as several copies |
| No | Search / access / Ask AI / sorting inside the API | Share the same data, scale together; splitting adds network hops and failure points |

Result: roughly 6–8 services plus shared infrastructure.

```
                       Load balancer (HTTPS)
                              │
            API service — stateless, 3+ copies
            search · Ask AI · Tell Atlas · access checks · audit
              │                              │
      Job queue (RabbitMQ or Kafka)    Model gateway (routes by model and load)
              │                              ├── Chat pool        (vLLM)
     Ingest workers — CPU pool               ├── Embedding pool   (nomic-embed)
     extract · OCR · chunk · sort            ├── Vision pool      (VLM / OCR model)
              │                              └── Speech pool      (faster-whisper)
              ▼
     PostgreSQL + pgvector (or Qdrant / Milvus at very large scale)
     File storage (NAS share or MinIO)
     Sign-in: organisation Active Directory through Keycloak (OIDC)
```

## 3. GPU layout

48 GB cards (L40S, RTX 6000 Ada, A6000) **cannot be split into isolated slices** (no MIG). Services sharing a card
get separate memory but compete for compute, so isolation comes from putting work on different cards.

**With 2 GPUs**

| GPU | Normal day | During a bulk load |
|---|---|---|
| GPU 1 | Chat only | Chat only (users unaffected) |
| GPU 2 | Embeddings, vision, speech + one overflow chat copy | Overflow chat scaled down; embeddings and vision get the card |

**With more GPUs:** each model gets its own pool of cards. Chat grows with active users; embeddings and vision grow
with document volume.

Several copies of a small model (e.g. the 1 GB embedding model) on one card don't help much: they share the same
compute. One copy with large batches is about as fast. Extra copies pay off when each gets its own GPU.

## 4. Autoscaling

1. New files become jobs in the queue (one per file or per page batch).
2. KEDA watches queue length and scales the matching deployment, e.g. "more than 1,000 waiting → add an ingest worker
   / an embedding copy".
3. Kubernetes starts the pods; each takes jobs from the queue. When the queue empties, extra pods stop.

| Service | Scales on | Min / max (2-GPU cluster, to tune) |
|---|---|---|
| API | CPU and request rate | 3 / 10 |
| Ingest workers | Queue length | 2 / 40 (CPU nodes) |
| Embeddings | Embedding queue length | 1 / limited by free GPUs |
| Vision | Vision queue length | 0–1 / limited by free GPUs |
| Chat | Requests waiting in vLLM | 1 / limited by free GPUs |
| Speech | Requests waiting | 1 / 2 |

Rules that matter:
- **Pods are elastic, GPUs aren't.** A GPU pod with no free card waits. On fixed hardware, autoscaling moves GPUs
  between jobs; the cluster grows only when machines are added.
- **Priority classes:** live chat and speech outrank bulk embedding and vision, so bulk work gives way, never users.
- **Warm starts:** model files cached on each GPU node, so a new copy starts in 30–60 s instead of downloading.
  Keep at least one copy of chat, embeddings and speech always running.

**Where bulk loads really take time (estimate, measure on the real hardware):** 50,000 documents is roughly 1–2.5
million text pieces, likely tens of minutes of embedding on one 48 GB card. Text extraction and OCR of scans on CPU,
and vision descriptions of images and scanned pages, are usually slower. Scaling the CPU ingest pool is where
autoscaling pays off most.

## 5. Platform

- **Kubernetes** with the **NVIDIA GPU operator**; **KEDA** for queue-based scaling.
- **Model serving:** vLLM for chat; a ready-made routing layer (vLLM production stack, KServe or Ray Serve) as the
  model gateway rather than custom code.
- **Data:** PostgreSQL with replicas; pgvector to start, a dedicated vector database if text pieces reach the hundreds
  of millions.
- **Monitoring from day one:** GPU use, queue lengths, answer times and errors per model (Prometheus + Grafana);
  central logs. These numbers decide when to add capacity, and of which kind.
- **Fully offline:** container images and model files come from an internal registry; no internet access needed.

## 6. Capacity planning

- Plan from active users, not accounts: typically 5–10% of users are active at the same moment.
- Measure in the stage 1 pilot: questions per active user per hour, answer length, and how many simultaneous
  conversations one chat copy serves within the target wait time. Those three numbers give the number of chat GPUs.
- 2 GPUs serve tens of people asking at once, not thousands.

## 7. What stage 1 must leave in place

| Built in stage 1 | Why stage 2 needs it |
|---|---|
| Each part in its own container (API, workers, chat, embeddings, voice) | Kubernetes runs and scales containers |
| A job queue between reading files and the AI | Autoscaling reacts to queue length |
| PostgreSQL instead of SQLite | Several API copies share one database |
| vLLM behind its standard API, reached by address | Moving a model to another GPU is a change of address |
| Live questions served before bulk reading | Becomes priority classes on the cluster |
| Access enforced in the database | New services can't bypass it |

If stage 1 skips any of these (e.g. keeps SQLite, or reads files inside the app), stage 2 becomes a rewrite.

## 8. Open questions for the stage 2 decision

- Expected users (accounts and peak simultaneous) and document volume, from the pilot and from ONGC.
- GPU model and count, and whether more can be added later.
- Existing Kubernetes or platform team on site, or a new cluster to run.
- High-availability target (e.g. survive one server down, or one site down).
- Where files live: an existing NAS/file share Atlas reads, or uploads into Atlas's own storage.
