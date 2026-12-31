# ADR 0001: Separate Control Plane and PyTorch-Free Serving Container

- **Status:** Accepted
- **Context:** ModelShip needs both heavy ML capabilities (PyTorch evaluation, ONNX export) and lightweight, fast-booting production inference serving.
- **Decision:** Split the FastAPI backend into `modelship.control_plane.app:app` (`Dockerfile.control_plane`) and `modelship.serve.app:app` (`Dockerfile`, `requirements-serve.txt`), enforcing strict import isolation.
- **Alternatives Considered:** Monolithic FastAPI container bundling PyTorch everywhere.
- **Consequences:** Serving images remain small and free of `torch`, `torchvision`, `mlflow`, `scipy`, `jwt`, and `modelship.control_plane` (verified in CI), at the cost of maintaining two Dockerfiles and HTTP/package boundaries.
