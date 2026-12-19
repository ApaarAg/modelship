"""PyTorch Dataset backed by ModelShip split manifests."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import torch
from PIL import Image
from torch.utils.data import Dataset

from modelship.exceptions import TrainingError
from modelship.hashing import hash_file
from modelship.preprocess.transforms import load_rgb_image

AllowedSplit = Literal["train", "val", "gate"]
_ALLOWED_SPLITS = frozenset({"train", "val", "gate"})


def load_split_samples(
    manifest_path: Path | str,
    *,
    allow_locked_test: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Load samples and compute the manifest SHA-256 digest.

    Raises:
        TrainingError: If the manifest is missing, malformed, or refers to a locked test split.
    """
    path = Path(manifest_path)
    if not path.is_file():
        raise TrainingError(
            f"Split manifest not found: {path}",
            details={"path": str(path)},
        )

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrainingError(
            f"Failed to parse split manifest '{path}': {exc}",
            details={"path": str(path)},
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("samples"), list):
        raise TrainingError(
            f"Malformed split manifest structure in '{path}'.",
            details={"path": str(path)},
        )

    split_name = payload.get("split")
    is_locked = bool(payload.get("locked", False))
    if not allow_locked_test and (split_name == "test" or is_locked):
        raise TrainingError(
            "Refusing to load locked 'test' split during training or tuning.",
            details={"path": str(path), "split": split_name, "locked": is_locked},
        )

    manifest_sha256 = hash_file(path)
    return payload["samples"], manifest_sha256


def build_class_to_idx(samples: list[dict[str, Any]]) -> dict[str, int]:
    """Build a deterministic sorted ``class_name -> 0..N-1`` mapping from manifest samples."""
    class_names = sorted({str(sample["class_name"]) for sample in samples})
    if not class_names:
        raise TrainingError("Cannot build class mapping from an empty manifest.")
    return {name: idx for idx, name in enumerate(class_names)}


class PetsManifestDataset(Dataset[tuple[torch.Tensor, int]]):
    """Lazy-loading PyTorch Dataset backed by a ModelShip split manifest."""

    def __init__(
        self,
        *,
        data_dir: Path | str,
        split: AllowedSplit,
        transform: Callable[[Image.Image], torch.Tensor] | None = None,
        class_to_idx: dict[str, int] | None = None,
        validate_paths: bool = True,
        manifest_path: Path | str | None = None,
    ) -> None:
        if split not in _ALLOWED_SPLITS:
            raise TrainingError(
                f"Invalid split {split!r} for training/evaluation; "
                "allowed splits are 'train', 'val', 'gate'.",
                details={"split": split},
            )

        pets_root = Path(data_dir) / "pets"
        self.extracted_dir = (pets_root / "extracted").resolve()
        self.manifest_path = (
            Path(manifest_path)
            if manifest_path is not None
            else (pets_root / "splits" / f"{split}.json")
        )
        self.split = split
        self.transform = transform

        samples, manifest_sha256 = load_split_samples(self.manifest_path)
        self.manifest_sha256 = manifest_sha256
        self.class_to_idx = (
            dict(class_to_idx) if class_to_idx is not None else build_class_to_idx(samples)
        )
        self.idx_to_class = {idx: name for name, idx in self.class_to_idx.items()}

        self.items: list[tuple[Path, int]] = []
        for idx, sample in enumerate(samples):
            rel_path = sample.get("relative_path")
            class_name = sample.get("class_name")
            if not isinstance(rel_path, str) or not isinstance(class_name, str):
                raise TrainingError(
                    f"Invalid sample entry at index {idx} in {self.manifest_path}.",
                    details={"index": idx},
                )
            if class_name not in self.class_to_idx:
                raise TrainingError(
                    f"Unknown class {class_name!r} in {self.manifest_path}.",
                    details={"class_name": class_name},
                )

            img_path = (self.extracted_dir / rel_path).resolve()
            if not img_path.is_relative_to(self.extracted_dir):
                raise TrainingError(
                    f"Unsafe relative path in manifest: {rel_path!r}",
                    details={"relative_path": rel_path},
                )
            if validate_paths and not img_path.is_file():
                raise TrainingError(
                    f"Missing image file referenced by {split} manifest: {img_path}",
                    details={"path": str(img_path)},
                )

            self.items.append((img_path, self.class_to_idx[class_name]))

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int) -> tuple[torch.Tensor, int]:
        img_path, label = self.items[index]
        image = load_rgb_image(img_path)
        if self.transform is not None:
            tensor = self.transform(image)
        else:
            from torchvision import transforms

            tensor = transforms.ToTensor()(image)
        return tensor, label
