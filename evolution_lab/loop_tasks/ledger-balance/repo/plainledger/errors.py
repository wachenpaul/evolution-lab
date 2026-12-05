"""Journal errors."""


class LedgerError(Exception):
    """A problem in the journal; ``str(error)`` is ``FILE:LINE: MESSAGE``."""

    def __init__(self, file, line, message):
        super().__init__(f'{file}:{line}: {message}')
        self.file = file
        self.line = line
        self.message = message
