"""Step 06 (Show / Observability): Langfuse + OpenInference Google ADK tracing."""

from __future__ import annotations

import functools
import inspect
import os
from collections.abc import Callable
from typing import Any, Literal, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

_instrumented = False


def is_langfuse_enabled() -> bool:
    """Return True when Langfuse credentials are present in the environment."""
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def init_observability() -> bool:
    """Initialize Langfuse and Google ADK OpenInference instrumentation once if configured."""
    global _instrumented
    if not is_langfuse_enabled():
        return False
    if _instrumented:
        return True

    from langfuse import get_client
    from openinference.instrumentation.google_adk import GoogleADKInstrumentor

    get_client()
    GoogleADKInstrumentor().instrument()
    _instrumented = True
    return True


def flush_observability() -> str | None:
    """Flush pending Langfuse spans and return the current trace ID if active."""
    if not is_langfuse_enabled():
        return None
    from langfuse import get_client

    client = get_client()
    trace_id = client.get_current_trace_id()
    client.flush()
    return trace_id


def current_trace_id() -> str | None:
    """Return the active Langfuse trace ID when enabled, else None."""
    if not is_langfuse_enabled():
        return None
    from langfuse import get_client

    return get_client().get_current_trace_id()


def traced(
    name: str,
    as_type: Literal["span", "generation", "tool", "agent", "chain"] = "span",
) -> Callable[[F], F]:
    """Wrap an async or sync function with Langfuse `@observe` only when keys are configured."""

    def decorator(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                if not init_observability():
                    return await fn(*args, **kwargs)
                from langfuse import observe

                observed = observe(name=name, as_type=as_type)(fn)
                return await observed(*args, **kwargs)

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            if not init_observability():
                return fn(*args, **kwargs)
            from langfuse import observe

            observed = observe(name=name, as_type=as_type)(fn)
            return observed(*args, **kwargs)

        return sync_wrapper  # type: ignore[return-value]

    return decorator
