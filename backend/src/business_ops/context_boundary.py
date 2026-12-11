"""Small method binder for context-bound business-operation services.

Legacy service entry points remain available to synthetic tests. When a service
is constructed with a verified request context, these wrappers replace supplied
actor/role/context arguments and run the service's record-scope guard before the
existing operation executes.
"""

from __future__ import annotations

from functools import wraps
import inspect
from typing import Any, Callable, Iterable


def bind_trusted_methods(
    service: Any,
    method_names: Iterable[str],
    guard: Callable[[str, dict[str, Any]], None],
) -> None:
    """Bind selected public methods to service.context without changing APIs."""
    context = getattr(service, "context", None)
    if context is None:
        return

    for method_name in method_names:
        original = getattr(service, method_name)
        signature = inspect.signature(original)

        @wraps(original)
        def bound(*args: Any, __name: str = method_name,
                  __original: Callable[..., Any] = original,
                  __signature: inspect.Signature = signature,
                  **kwargs: Any) -> Any:
            bound_arguments = __signature.bind_partial(*args, **kwargs)
            arguments = bound_arguments.arguments
            if "actor_user_id" in __signature.parameters:
                arguments["actor_user_id"] = context.user_id
            if "actor_role" in __signature.parameters:
                arguments["actor_role"] = context.role
            if "context" in __signature.parameters:
                arguments["context"] = context
            guard(__name, arguments)
            return __original(*bound_arguments.args, **bound_arguments.kwargs)

        setattr(service, method_name, bound)
