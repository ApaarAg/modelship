"""Reproducibility utilities for deterministic seeding and DataLoader workers."""

import random

import numpy as np
import torch


def set_seed(seed: int, *, deterministic_cudnn: bool = True) -> None:
    """Seed Python, NumPy, and PyTorch (CPU + CUDA) for reproducibility."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    if deterministic_cudnn:
        if hasattr(torch.backends, "cudnn"):
            torch.backends.cudnn.deterministic = True
            torch.backends.cudnn.benchmark = False
        torch.use_deterministic_algorithms(True, warn_only=True)


def seed_worker(worker_id: int) -> None:
    """Top-level picklable DataLoader ``worker_init_fn`` for Windows compatibility."""
    worker_seed = torch.initial_seed() % (2**32)
    np.random.seed(worker_seed)
    random.seed(worker_seed)


def make_generator(seed: int) -> torch.Generator:
    """Create a seeded PyTorch ``Generator`` for DataLoader shuffling."""
    generator = torch.Generator()
    generator.manual_seed(seed)
    return generator
