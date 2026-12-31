"""Image preprocessing transforms and contract specifications for Oxford-IIIT Pets."""

from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from torchvision import transforms

from modelship.contracts.models import PreprocessSpec, PreprocessStep
from modelship.exceptions import TrainingError

AugmentationLevel = Literal["none", "standard", "strong"]

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
RESIZE_SHORTER_SIDE = 256
CROP_SIZE = 224


def load_rgb_image(path: Path | str) -> Image.Image:
    """Open an image, apply EXIF orientation correction, and convert to RGB.

    Raises:
        TrainingError: If the image file is missing, unreadable, or corrupted.
    """
    img_path = Path(path)
    if not img_path.is_file():
        raise TrainingError(
            f"Image file not found: {img_path}",
            details={"path": str(img_path)},
        )

    try:
        with Image.open(img_path) as img:
            oriented = ImageOps.exif_transpose(img)
            return oriented.convert("RGB")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise TrainingError(
            f"Corrupted or unreadable image file '{img_path}': {exc}",
            details={"path": str(img_path)},
        ) from exc


def build_train_transforms(
    augmentation: AugmentationLevel = "standard",
) -> transforms.Compose:
    """Build training transforms with configurable augmentation strength."""
    if augmentation == "none":
        return build_eval_transforms()

    if augmentation == "standard":
        return transforms.Compose(
            [
                transforms.RandomResizedCrop(CROP_SIZE, scale=(0.8, 1.0)),
                transforms.RandomHorizontalFlip(p=0.5),
                transforms.ColorJitter(brightness=0.15, contrast=0.15, saturation=0.15, hue=0.05),
                transforms.ToTensor(),
                transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
            ]
        )

    if augmentation == "strong":
        return transforms.Compose(
            [
                transforms.RandomResizedCrop(CROP_SIZE, scale=(0.6, 1.0)),
                transforms.RandomHorizontalFlip(p=0.5),
                transforms.RandomRotation(degrees=15),
                transforms.ColorJitter(brightness=0.25, contrast=0.25, saturation=0.25, hue=0.08),
                transforms.ToTensor(),
                transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
            ]
        )

    raise TrainingError(
        f"Unsupported augmentation level: {augmentation!r}",
        details={"augmentation": augmentation},
    )


def build_eval_transforms() -> transforms.Compose:
    """Build evaluation transforms (resize shorter side 256, center crop 224x224)."""
    return transforms.Compose(
        [
            transforms.Resize(RESIZE_SHORTER_SIDE),
            transforms.CenterCrop(CROP_SIZE),
            transforms.ToTensor(),
            transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
        ]
    )


def build_preprocess_spec(
    augmentation: AugmentationLevel = "standard",
) -> PreprocessSpec:
    """Build a canonical-JSON-safe ``PreprocessSpec`` contract for inference/packaging."""
    return PreprocessSpec(
        pipeline_name="pets-resnet18-imagenet-224",
        steps=[
            PreprocessStep(
                name="exif_and_rgb",
                kind="image_decode",
                params={"exif_transpose": True, "color_mode": "RGB"},
            ),
            PreprocessStep(
                name="resize_shorter_side",
                kind="resize",
                params={"shorter_side": RESIZE_SHORTER_SIDE},
            ),
            PreprocessStep(
                name="center_crop",
                kind="crop",
                params={"width": CROP_SIZE, "height": CROP_SIZE},
            ),
            PreprocessStep(
                name="imagenet_normalize",
                kind="normalize",
                params={"preset": "IMAGENET1K_V1", "rescale_0_1": True},
            ),
            PreprocessStep(
                name="train_augmentation",
                kind="augmentation",
                params={"level": augmentation},
            ),
        ],
    )
