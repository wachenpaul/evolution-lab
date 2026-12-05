class PebbleError(Exception):
    """A Pebble syntax or runtime error. ``str(error)`` is the line printed to standard error."""

    def __init__(self, kind: str, message: str, line: int):
        super().__init__(f'line {line}: {kind}: {message}')
        self.kind, self.message, self.line = kind, message, line
