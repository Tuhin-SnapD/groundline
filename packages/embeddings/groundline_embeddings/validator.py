"""Embedding model dimension validation (`ADR-007`)."""

from groundline_core import DimensionMismatchError, ModelSpec


class ModelValidator:
    """Validates provider output dimensions against configured IndexConfiguration."""

    @staticmethod
    def assert_compatible(returned_dim: int, expected: ModelSpec | int) -> None:
        """Raise DimensionMismatchError if embedding vector size mismatches IndexConfiguration."""
        expected_dim = expected.dimensions if isinstance(expected, ModelSpec) else expected
        if returned_dim != expected_dim:
            raise DimensionMismatchError(
                f"Embedding vector dimension mismatch: expected {expected_dim}, got {returned_dim}."
            )
