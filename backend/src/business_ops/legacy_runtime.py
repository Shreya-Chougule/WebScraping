"""Guard for unscoped, process-local Member 4 service implementations."""

import os


def require_synthetic_test_runtime() -> None:
    """Permit legacy global/in-memory services only under pytest test config.

    This is a defensive boundary, not a test bypass: both environment selectors
    must explicitly say ``test``. Production and ordinary local development
    must use a tenant-bound implementation, which is not yet fully available.
    """
    environment = (os.getenv("ENVIRONMENT") or "").strip().lower()
    app_environment = (os.getenv("APP_ENV") or "").strip().lower()
    if environment != "test" or app_environment != "test":
        raise RuntimeError(
            "Unscoped Business Operations services are restricted to synthetic tests."
        )
