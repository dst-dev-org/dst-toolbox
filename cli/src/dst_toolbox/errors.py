"""Expected failures. Never put user paths or raw exceptions into diagnostics."""


class Problem(Exception):
    def __init__(self, code, message, *, status=1, **context):
        super().__init__(message)
        self.code = code
        self.status = status
        self.context = context


def limit(value, maximum, field):
    if value > maximum:
        raise Problem("limit_exceeded", "超过实验版读取上限", status=2,
                      field=field, value=value, maximum=maximum)
