"""Step 06 (Show / Observability): Langfuse tracing, prompt management, and eval scoring."""

from __future__ import annotations

import functools
import inspect
import os
from collections.abc import Callable
from typing import Any, Literal, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

_instrumented = False
_PROMPT_CACHE_TTL_SECONDS = 60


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


def resolve_prompt(
    name: str,
    fallback: str,
    *,
    label: str | None = None,
) -> tuple[str, Any | None]:
    """Fetch a managed text prompt from Langfuse with a safe local fallback."""
    if not init_observability():
        return fallback, None

    try:
        from langfuse import get_client

        client = get_client()
        kwargs: dict[str, Any] = {
            "fallback": fallback,
            "cache_ttl_seconds": _PROMPT_CACHE_TTL_SECONDS,
        }
        if label:
            kwargs["label"] = label
        prompt_client = client.get_prompt(name, **kwargs)
        compiled = prompt_client.compile() if hasattr(prompt_client, "compile") else getattr(prompt_client, "prompt", fallback)
        prompt_text = compiled if isinstance(compiled, str) and compiled.strip() else fallback
        return prompt_text, prompt_client
    except Exception:
        return fallback, None


def attach_prompt_metadata(prompt_name: str, prompt_client: Any | None, *, model: str | None = None) -> None:
    """Attach prompt version metadata (and generation prompt link when active) to the current Langfuse span."""
    if not is_langfuse_enabled():
        return
    try:
        from langfuse import get_client

        client = get_client()
        version = getattr(prompt_client, "version", None) if prompt_client is not None else None
        meta = {
            "prompt_name": prompt_name,
            "prompt_version": version,
            "prompt_source": "langfuse" if version is not None else "fallback",
        }
        client.update_current_span(metadata=meta)
        if prompt_client is not None and version is not None:
            try:
                client.update_current_generation(prompt=prompt_client, model=model, metadata=meta)
            except Exception:
                pass
    except Exception:
        pass


def score_pipeline_trace(reports: list[Any]) -> None:
    """Record deterministic Step 04/05 evaluation metrics onto the active Langfuse trace."""
    if not is_langfuse_enabled() or not reports:
        return
    try:
        from langfuse import get_client

        client = get_client()
        total_verified = sum(len(getattr(r, "verified_timeline", [])) for r in reports)
        total_dropped = sum(len(getattr(r, "dropped_sources", [])) for r in reports)
        total_checked = total_verified + total_dropped
        pass_rate = round(total_verified / total_checked, 4) if total_checked > 0 else 0.0
        has_verified = 1 if total_verified > 0 else 0
        primary_verdict = str(getattr(reports[0], "verdict", "no_original_source"))

        client.score_current_trace(name="statements_extracted", value=float(len(reports)), data_type="NUMERIC")
        client.score_current_trace(name="sources_verified_count", value=float(total_verified), data_type="NUMERIC")
        client.score_current_trace(name="verification_pass_rate", value=pass_rate, data_type="NUMERIC")
        client.score_current_trace(name="has_verified_source", value=has_verified, data_type="BOOLEAN")
        client.score_current_trace(name="primary_verdict", value=primary_verdict, data_type="CATEGORICAL")
    except Exception:
        pass


def record_user_feedback(trace_id: str, value: int, comment: str | None = None) -> bool:
    """Record a thumbs-up (1) or thumbs-down (0) user feedback score on a Langfuse trace."""
    if not init_observability():
        return False
    from langfuse import get_client

    client = get_client()
    client.create_score(
        trace_id=trace_id,
        name="user_feedback",
        value=value,
        data_type="BOOLEAN",
        comment=comment.strip() if comment and comment.strip() else None,
    )
    client.flush()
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
