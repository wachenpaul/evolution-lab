class SQLError(Exception):
    """Every error the engine reports. ``str(error)`` is the exact message from the specification."""
