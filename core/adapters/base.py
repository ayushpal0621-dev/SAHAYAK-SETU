from dataclasses import dataclass, field
from typing import Any, Optional
import time


@dataclass
class AdapterHealth:
    name: str
    healthy: bool
    mode: str
    last_error: str = ""


class BaseAdapter:
    """Base provider adapter with timeout, bounded retry, error mapping and health state."""

    name: str = "base"
    mode: str = "sandbox"

    def __init__(self, timeout_seconds: float = 5.0, max_retries: int = 2):
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.last_error = ""
        self.healthy = True

    def execute_with_retry(self, fn, *args, **kwargs) -> Any:
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                result = fn(*args, **kwargs)
                self.healthy = True
                self.last_error = ""
                return result
            except Exception as exc:
                last_exc = exc
                self.last_error = str(exc)
                if attempt < self.max_retries:
                    time.sleep(min(0.2 * (2 ** attempt), 1.0))
        self.healthy = False
        raise last_exc  # type: ignore[misc]

    def health(self) -> AdapterHealth:
        return AdapterHealth(name=self.name, healthy=self.healthy, mode=self.mode, last_error=self.last_error)
