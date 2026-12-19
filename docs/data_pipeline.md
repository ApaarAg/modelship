# ModelShip Data Pipeline Guide (Oxford-IIIT Pets)

## 1. Dataset Source & Licensing

- **Dataset:** Oxford-IIIT Pet Dataset (37 cat and dog breeds)
- **Official Homepage:** https://www.robots.ox.ac.uk/~vgg/data/pets/
- **Official Archives (pinned in [src/modelship/data/sources.py](../backend/src/modelship/data/sources.py)):**
  - `images.tar.gz`: `https://www.robots.ox.ac.uk/~vgg/data/pets/data/images.tar.gz`
    - Size: `791,918,971` bytes
    - Verified SHA-256: `67195c5e1c01f1ab5f9b6a5d22b8c27a580d896ece458917e61d459337fa318d`
  - `annotations.tar.gz`: `https://www.robots.ox.ac.uk/~vgg/data/pets/data/annotations.tar.gz`
    - Size: `19,173,078` bytes
    - Verified SHA-256: `52425fb6de5c424942b7626b428656fcbd798db970a937df61750c0f1d358e91`
- **Licensing & Redistribution Limitations:**
  - Provided by the Oxford Visual Geometry Group (VGG) under a **Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)** license.
  - ModelShip **does not** redistribute the original images; `mship data pull` fetches them directly from the official Oxford VGG server and caches them locally under `.modelship/data/pets/` (gitignored).

---

## 2. Download, Caching & Safe Extraction

`mship data pull` performs:
1. Streaming download with progress reporting (`rich`) and exponential-backoff retries.
2. Size and SHA-256 checksum verification (`modelship.hashing`) before committing `.part` files.
3. Existing-cache detection: valid cached archives are reused without re-downloading.
4. Corrupted-cache detection: incomplete or checksum-mismatched cached archives raise `ArtifactIntegrityError` instead of being silently accepted (use `--force` to re-download).
5. Safe `tar.gz` extraction: rejects absolute paths, `..` traversal, symlinks, hardlinks, and special device files.

---

## 3. Directory Structure

```text
.modelship/data/pets/
├── raw/                         # Cached official .tar.gz archives (gitignored, DVC-cached)
├── extracted/
│   ├── images/                  # Extracted image files (7,393 files)
│   └── annotations/             # list.txt, trainval.txt, test.txt, trimaps/, xmls/
├── quarantine/                  # Corrupted/unreadable samples moved here + quarantine_manifest.json
├── reports/
│   ├── inspection.json          # Class counts, formats, dimensions, duplicates, missing/corrupt
│   └── validation.json          # Integrity, leakage, imbalance, and checksum verification report
└── splits/
    ├── train.json               # 65% of official trainval (canonical JSON)
    ├── val.json                 # 15% of official trainval (canonical JSON)
    ├── gate.json                # 20% of official trainval (canonical JSON)
    ├── test.json                # Official test partition (locked for final evaluation only)
    └── splits_summary.json      # Seed, ratios, and per-class counts
```

---

## 4. Verified Dataset Statistics

From `mship data inspect` on the official Oxford-IIIT Pets release:

- **Total annotated images (`annotations/list.txt`):** `7,349`
- **Total valid images:** `7,349`
- **Classes:** `37`
- **Missing / corrupted / duplicate images:** `0` missing, `0` corrupted, `0` content duplicates
- **Image formats:** `JPEG` (`7,345`), `PNG` (`4`)
- **Dimensions:** width `114`–`3264` px, height `103`–`2606` px (`1,017` unique dimensions)

### Class Distribution (37 Classes)

| Class | Count | Class | Count | Class | Count |
| --- | ---: | --- | ---: | --- | ---: |
| `Abyssinian` | 198 | `american_bulldog` | 200 | `miniature_pinscher` | 200 |
| `Bengal` | 200 | `american_pit_bull_terrier` | 200 | `newfoundland` | 196 |
| `Birman` | 200 | `basset_hound` | 200 | `pomeranian` | 200 |
| `Bombay` | 184 | `beagle` | 200 | `pug` | 200 |
| `British_Shorthair` | 200 | `boxer` | 199 | `saint_bernard` | 200 |
| `Egyptian_Mau` | 190 | `chihuahua` | 200 | `samoyed` | 200 |
| `Maine_Coon` | 200 | `english_cocker_spaniel` | 196 | `scottish_terrier` | 199 |
| `Persian` | 200 | `english_setter` | 200 | `shiba_inu` | 200 |
| `Ragdoll` | 200 | `german_shorthaired` | 200 | `staffordshire_bull_terrier` | 189 |
| `Russian_Blue` | 200 | `great_pyrenees` | 200 | `wheaten_terrier` | 200 |
| `Siamese` | 199 | `havanese` | 200 | `yorkshire_terrier` | 200 |
| `Sphynx` | 200 | `japanese_chin` | 200 | | |
| | | `keeshond` | 199 | | |
| | | `leonberger` | 200 | | |

---

## 5. Split Strategy & Known Limitations

- **Source partitions:** Uses official `annotations/trainval.txt` (`3,680` images) and `annotations/test.txt` (`3,669` images).
- **Trainval split:** Stratified per breed class with deterministic seed (`--seed 42`):
  - **`train` (65%):** `2,393` images
  - **`val` (15%):** `551` images
  - **`gate` (20%):** `736` images (release gate evaluation)
- **Locked test partition:** Official `test.txt` (`3,669` images) is written to `test.json` with `"locked": true` and must **never** be used for hyperparameter tuning, model selection, or release gates.
- **Known dataset limitations:**
  1. **Identity-independence not applicable:** Oxford-IIIT Pets does not provide individual animal, owner, or photographer IDs, so patient/identity-independent splitting is not applicable.
  2. **44 unreferenced files in `images/`:** The official `images.tar.gz` archive extracts `7,393` files, of which `44` (`3` `.mat` files and `41` unannotated `.jpg` files) are not referenced in `annotations/list.txt`. They are recorded in `inspection.json` under `unreferenced_files` and excluded from all splits.

---

## 6. Validation Checks

`mship data validate` fails with `DataValidationError` if any critical check fails:
- Missing split manifests or malformed manifest JSON
- Invalid class IDs (`1..37`) or empty class names
- Duplicate paths within a split
- Split leakage (same `image_id` or `relative_path` across `train`, `val`, `gate`, `test`)
- Cross-split duplicate image content (identical SHA-256 across different splits)
- Missing image files, file size mismatches, or SHA-256 mismatches
- Corrupted/unreadable images (verified via Pillow `Image.verify()`)
- Severe class imbalance (`max_count / min_count > max_imbalance_ratio`)

---

## 7. DVC Integration & Reproduction

DVC is configured for **local-only storage** in `.dvc/` (no cloud remote is configured in this milestone).
- `.modelship/` is gitignored so large raw images and archives never enter Git.
- `dvc.yaml` defines 4 reproducible stages (`pull → inspect → split → validate`) parameterized by `params.yaml` (`seed: 42`, `expected_classes: 37`, `max_imbalance_ratio: 5.0`), with `dvc.lock` recording exact dependency and output hashes.

### Reproducing the Pipeline (Windows PowerShell)

```powershell
.\.venv\Scripts\Activate.ps1

# Reproduce full DVC pipeline (uses cached archives if already pulled)
dvc repro

# Check DVC status and pipeline DAG
dvc status
dvc dag

# Or run individual ModelShip CLI commands
mship data pull
mship data inspect
mship data split --seed 42
mship data validate
mship data status
```
