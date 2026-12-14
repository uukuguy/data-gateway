"""Typed exceptions for P10 bus access client."""


class BusAccessError(RuntimeError):
    def __init__(
        self,
        category: str,
        code: str,
        message: str | None = None,
        *,
        source_code: str | None = None,
        http_status: int = 0,
        call_id: str | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message or code)
        self.category = category
        self.code = code
        self.source_code = source_code
        self.http_status = http_status
        self.call_id = call_id
        self.retryable = retryable
