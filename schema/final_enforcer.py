from schema.validator import ValidationError


def enforce_final(obj: dict, actual_written: list[str]) -> None:
    """Cross-validate the final response against actual runtime state."""
    data = obj.get("data", {})
    declared = data.get("files_written", [])

    declared_set = set(declared)
    actual_set   = set(actual_written)

    missing = actual_set - declared_set
    phantom = declared_set - actual_set

    if missing or phantom:
        parts = []
        if missing:
            parts.append(f"written but not declared: {sorted(missing)}")
        if phantom:
            parts.append(f"declared but not written: {sorted(phantom)}")
        raise ValidationError(
            "final.data.files_written does not reflect actual execution — "
            + "; ".join(parts)
        )
