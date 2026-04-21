class ContextBudget:
    def __init__(self, max_bytes: int):
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._max_bytes = max_bytes
        self._used = 0

    @property
    def remaining(self) -> int:
        return max(0, self._max_bytes - self._used)

    def consume(self, content: str, label: str = "") -> tuple[str, bool]:
        data = content.encode("utf-8")
        available = self.remaining
        was_truncated = len(data) > available
        text = _truncate_at_line_boundary(data, available)
        if not text.endswith("\n"):
            text += "\n"
        if was_truncated:
            text += "<truncated>\n"
        self._used += min(len(data), available)
        return text, was_truncated


def _truncate_at_line_boundary(data: bytes, max_bytes: int) -> str:
    chunk = data[:max_bytes]
    text = chunk.decode("utf-8", errors="replace")
    last_newline = text.rfind("\n")
    if last_newline == -1:
        return text
    return text[: last_newline + 1]
