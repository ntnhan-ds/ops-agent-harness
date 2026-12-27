import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from agent.core.errors import AgentError, LimitReached

T = TypeVar("T")


async def execute_with_retry(
    operation: Callable[[], Awaitable[T]],
    *,
    deadline: float,
    timeout: float,
    retries: int,
    on_event: Callable[[str, dict], None],
    kind: str,
) -> T:
    for attempt in range(retries + 1):
        remaining = deadline - time.time()
        if remaining <= 0:
            raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
        started = time.monotonic()
        on_event(kind + "_attempt", {"attempt": attempt + 1})
        try:
            result = await asyncio.wait_for(operation(), min(timeout, remaining))
            if time.time() >= deadline:
                raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
            on_event(
                kind + "_success",
                {
                    "attempt": attempt + 1,
                    "latency_ms": round((time.monotonic() - started) * 1000, 2),
                },
            )
            return result
        except LimitReached:
            raise
        except TimeoutError:
            if time.time() >= deadline:
                raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
            error = AgentError(kind + "_timeout", f"{kind} attempt timed out", True)
        except AgentError as exc:
            error = exc
        except Exception:
            error = AgentError(kind + "_error", f"{kind} internal error")
        on_event(
            kind + "_failure",
            {
                "attempt": attempt + 1,
                **error.as_dict(),
                "latency_ms": round((time.monotonic() - started) * 1000, 2),
            },
        )
        if not error.retryable or attempt >= retries:
            raise error
        delay = min(0.1 * 2**attempt, 1.0)
        if time.time() + delay >= deadline:
            raise LimitReached("deadline_exceeded", "Insufficient time for retry")
        on_event(kind + "_retry", {"next_attempt": attempt + 2, "delay_seconds": delay})
        await asyncio.sleep(delay)
    raise AssertionError("unreachable")
