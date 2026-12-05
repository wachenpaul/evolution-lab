"""Error type raised for invalid patterns and templates."""


class error(Exception):
    """Raised when a pattern or a replacement template is invalid."""

    def __init__(self, msg, pattern=None, pos=None):
        super().__init__(msg)
        self.msg = msg
        self.pattern = pattern
        self.pos = pos
