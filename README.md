# ModelShip

**ModelShip** is an open-source ML Release Engineering Toolkit for managing the full ML model release lifecycle:

`Train → Package → Validate → Release → Deploy → Monitor → Rollback`

## Milestone 1: Project Foundation

This initial milestone provides:

- `src/modelship` package layout and subpackage boundaries
- Central environment-based configuration (`MODELSHIP_*`)
- Custom exception hierarchy (`ModelShipError`)
- Structured logging (console and JSON formats)
- `mship` CLI with `mship --help`, `mship version`, and `mship doctor`

## Milestone 2: Core Contracts & Artifact Integrity

- Versioned Pydantic 2 contracts in `modelship.contracts`
- Restricted canonical JSON serializer (UTF-8, sorted keys, NFC-only strings, no floats/NaN/Infinity)
- Deterministic SHA-256 file & directory hashing in `modelship.hashing`
- Candidate manifest serialization & checkpoint verification in `modelship.candidate`
- CLI commands: `mship hash file`, `mship hash directory`, `mship candidate validate`

## Quickstart (Windows PowerShell)

```powershell
uv venv --python 3.12
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
mship --help
mship version
mship doctor
mship hash file .\README.md
mship hash directory .\src\modelship
```
