"""Shared source failures for hosted providers and gateway budgets."""
class SourceError(RuntimeError):
    def __init__(self, reason, message, **scope):
        super().__init__(message)
        self.reason = reason
        self.scope = scope
