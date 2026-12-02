"""Base contract class with schema versioning and canonical JSON support."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError

from modelship.contracts.canonical_json import canonical_dumps, canonical_dumps_bytes
from modelship.exceptions import ContractValidationError

CURRENT_SCHEMA_VERSION = "1.0.0"
SchemaVersion = Literal["1.0.0"]


class ModelShipContract(BaseModel):
    """Base class for all versioned, immutable ModelShip data contracts."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )

    schema_version: SchemaVersion = CURRENT_SCHEMA_VERSION

    def to_canonical_json(self) -> str:
        """Serialize this contract to restricted canonical JSON."""
        return canonical_dumps(self.model_dump(mode="python"))

    def to_canonical_bytes(self) -> bytes:
        """Serialize this contract to UTF-8 restricted canonical JSON bytes."""
        return canonical_dumps_bytes(self.model_dump(mode="python"))

    @classmethod
    def from_json(cls, raw: str | bytes) -> Self:
        """Deserialize and validate a contract from JSON text or UTF-8 bytes.

        Raises:
            ContractValidationError: If JSON decoding or schema validation fails.
        """
        try:
            return cls.model_validate_json(raw)
        except ValidationError as exc:
            error_fields = [
                ".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()
            ]
            raise ContractValidationError(
                f"Invalid {cls.__name__} contract.",
                details={"contract": cls.__name__, "fields": error_fields, "errors": str(exc)},
            ) from exc
