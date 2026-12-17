# Kubernetes Verification Evidence — Northwind Group Enterprise RAG Copilot (D6 / R9)

## 1. Kubernetes Manifests (`k8s/`)
All Kubernetes resources are defined in `k8s/` and validated for YAML syntax and resource kinds:

| File | Resources | Key Security & Resilience Controls |
| --- | --- | --- |
| `k8s/namespace.yaml` | `Namespace` (`northwind-copilot`) | Isolated namespace |
| `k8s/configmap.yaml` | `ConfigMap` (`copilot-config`) | Non-secret runtime settings, thresholds, Qdrant/API URLs |
| `k8s/secret.yaml` | `Secret` (`copilot-secrets`) | Placeholder values only (`REPLACE_WITH_*`) |
| `k8s/qdrant.yaml` | `PersistentVolumeClaim`, `Deployment`, `Service` | `/readyz` & `/healthz` probes, CPU/memory requests & limits |
| `k8s/api.yaml` | `Deployment`, `Service` | `runAsNonRoot: true`, `readinessProbe` on `/api/v1/health` (port 8000), `livenessProbe` on `/api/v1/health/live`, resource limits |
| `k8s/frontend.yaml` | `Deployment`, `Service` (`NodePort: 30080`) | `runAsNonRoot: true`, HTTP probes, resource limits |
| `k8s/streamlit.yaml` | `Deployment`, `Service` (`NodePort: 30501`) | `runAsNonRoot: true`, `/_stcore/health` probes, resource limits |

## 2. Manifest Validation & Host Environment Note
- YAML parsing across all 7 files passed (`YAML_OK` for `api.yaml`, `configmap.yaml`, `frontend.yaml`, `namespace.yaml`, `qdrant.yaml`, `secret.yaml`, `streamlit.yaml`).
- On this Windows host, no Kubernetes cluster API server was running (`localhost:8080` refused connection during `kubectl cluster-info` and `kubectl apply --dry-run=client`) and Docker Desktop's container runtime left started containers in `Created` state.
- Therefore, live pod scheduling (`kubectl get pods`) should be executed on a target `kind` / `minikube` / Docker Desktop Kubernetes cluster using:
  ```bash
  kubectl apply -f k8s/
  kubectl -n northwind-copilot get pods
  ```

## 3. Readiness Probe Verification (`GET /api/v1/health` -> `503` when Vector Store Unreachable)
Verified directly via `tests/test_api_health_and_schema.py::test_health_readiness_ok_and_503_when_vector_store_unreachable` and live server startup:
- **Vector store reachable:** `GET /api/v1/health` returns **HTTP `200 OK`** with `{"status": "ready", "vector_store_ok": true, "model_provider_ok": true}`.
- **Vector store unreachable:** `GET /api/v1/health` returns **HTTP `503 Service Unavailable`** with `{"status": "degraded", "vector_store_ok": false}`, causing Kubernetes to mark the API pod `NotReady` and remove it from Service endpoints while `GET /api/v1/health/live` stays `200` (`alive`).
