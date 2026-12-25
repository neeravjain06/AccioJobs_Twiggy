def is_bad_value(error) -> bool:
    """Postgres error class 22: the caller sent a value it can't store, such as a huge number."""
    return (getattr(error.orig, "sqlstate", None) or "").startswith("22")
