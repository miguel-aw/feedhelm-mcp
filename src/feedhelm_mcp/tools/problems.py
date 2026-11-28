"""Local, pre-HTTP problems carried as catalog keys (localized when shown)."""


class ToolProblem(Exception):
    def __init__(self, key: str, **fields: str | int) -> None:
        self.key = key
        self.fields: dict[str, str | int] = dict(fields)
        super().__init__(f"tool problem key={key}")
