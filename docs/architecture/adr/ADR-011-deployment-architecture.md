# ADR-011: Deployment Architecture

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-001`
- **Infrastructure Classification:** Required (`Docker` / `Docker Compose`); Future (`Kubernetes` Helm / Kustomize)

---

## Context

`RAG-PRD-001` NFR-04 requires independent scaling of API, document processing workers, embedding, retrieval, and reranking workloads. NFR-06 requires the platform to run locally through Docker-based infrastructure and be deployable in containerized environments.

## Problem Statement

How should Groundline package its runtimes and orchestrate dependencies across local development, CI integration testing, and multi-tenant production environments?

## Decision Drivers

- **NFR-06:** Reproducible one-command local startup via Docker Compose.
- **NFR-04:** Independent horizontal scaling of stateless API, async workers, vector storage, and optional inference services.
- **NFR-03 / NFR-05:** Non-root containers, explicit health checks, deterministic configuration via environment variables, clean CI verification.

## Alternatives Considered

### Option A: Multi-Stage OCI Containers + Profiled `Docker Compose` (Local/CI) + `Kubernetes` Manifests/Helm (Production) [PROPOSED]
- Build slim non-root Python 3.12+ OCI images (`groundline-api`, `groundline-worker`) using deterministic lockfiles (`uv`/`pip`).
- Local `docker-compose.yml` uses Compose profiles (`core`, `observability`, `local-models`, `opensearch`) so developers spin up only what they need.
- Production deploys via Kubernetes with independent Deployments/StatefulSets, HPA/KEDA autoscaling, PodDisruptionBudgets, and NetworkPolicies.

### Option B: Bare-Metal Python Virtualenvs + Local Services
- Require developers to install Postgres, Qdrant, Redis, and MinIO natively on host OS.

### Option C: Kubernetes-Only (Kind/Minikube Required Locally)
- Mandate local Kubernetes clusters for all development.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Profiled Docker Compose + K8s Production** | Fast, deterministic local onboarding on Windows/macOS/Linux; exact parity for Postgres/Qdrant/Redis/MinIO; seamless K8s scaling path | Requires maintaining both Compose definitions and K8s Helm charts |
| **B: Bare-Metal Host Installs** | Low virtualization overhead | Works-on-my-machine drift, complex Windows/Linux parity, violates NFR-06 |
| **C: Local K8s Only** | High prod parity | Heavy local RAM/CPU drain slows developer feedback loops |

## Operational Implications

- **Compose Profiles:**
  - `core`: `api`, `worker-ingestion`, `worker-eval`, `postgres`, `qdrant`, `redis`, `minio`.
  - `observability`: `otel-collector`, `prometheus`, `grafana`.
  - `local-models` (optional): `ollama` + `reranker-sidecar`.
  - `opensearch` (optional): `opensearch` lexical search node.
- **Graceful Shutdown & Health:** API and workers implement `/health/live`, `/health/ready`, and `SIGTERM` drain handlers (finishing in-flight HTTP requests / acknowledging or cleanly releasing Redis Stream messages before exit).
- **Migrations:** Dedicated one-shot migration job (`alembic upgrade head`) runs prior to `api`/`worker` rollout rather than racing inside concurrent app replicas.

## Security Implications

- All containers run as non-root UIDs, read-only root filesystems where practical, minimal OS packages, and internal Docker/K8s network segmentation (databases/Qdrant/Redis/MinIO have zero public ingress).
- Secrets are injected via runtime environment/Secret mounts, never baked into container images.

## Cost Implications

- Profiled Compose keeps baseline developer laptops lean (~2–4 GB RAM for `core` stack without JVM clusters or local LLMs).
- K8s HPA + KEDA scale worker replicas down during off-peak ingestion windows.

## Proposed Decision

Adopt **Non-Root OCI Container Images** orchestrated by **Profiled Docker Compose** for local development/CI and **Kubernetes** for production scaling.

- **Why it fits:** Satisfies NFR-04 (independent workload scaling) and NFR-06 (Docker portability) with optimal developer ergonomics.
- **Why alternatives were rejected/deferred:** Host-native installs cause drift; mandatory local K8s hurts developer velocity.
- **Lock-in & Migration Path:** Standard OCI images and 12-factor configuration run identically on AWS EKS, GCP GKE, Azure AKS, bare-metal K8s, or single-VM Docker Compose.

## Consequences

- Bootstrap milestone (after architecture approval) will define exact Dockerfiles, Compose profiles, healthchecks, and migration entrypoint conventions in a formal Bootstrap Specification.
