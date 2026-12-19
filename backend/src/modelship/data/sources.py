"""Official dataset source definitions for Oxford-IIIT Pets."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ArchiveSource:
    """Pinned remote archive specification."""

    name: str
    url: str
    filename: str
    expected_bytes: int | None = None
    expected_sha256: str | None = None


PETS_DATASET_HOMEPAGE = "https://www.robots.ox.ac.uk/~vgg/data/pets/"
PETS_EXPECTED_CLASS_COUNT = 37

# Official Oxford-IIIT Pets archives from Oxford VGG.
# Content-Length and SHA-256 checksums verified from the official archives.
PETS_ARCHIVES: tuple[ArchiveSource, ...] = (
    ArchiveSource(
        name="images",
        url="https://www.robots.ox.ac.uk/~vgg/data/pets/data/images.tar.gz",
        filename="images.tar.gz",
        expected_bytes=791_918_971,
        expected_sha256="67195c5e1c01f1ab5f9b6a5d22b8c27a580d896ece458917e61d459337fa318d",
    ),
    ArchiveSource(
        name="annotations",
        url="https://www.robots.ox.ac.uk/~vgg/data/pets/data/annotations.tar.gz",
        filename="annotations.tar.gz",
        expected_bytes=19_173_078,
        expected_sha256="52425fb6de5c424942b7626b428656fcbd798db970a937df61750c0f1d358e91",
    ),
)
