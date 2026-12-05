"""Validation error for cron expressions."""


class CronError(ValueError):
    """Invalid cron expression.

    ``str(error)`` is ``"<field>: <code>: <item>"``, for example
    ``"minute: out-of-range: 61"``.
    """

    def __init__(self, field, code, item):
        super().__init__(f'{field}: {code}: {item}')
        self.field = field
        self.code = code
        self.item = item
