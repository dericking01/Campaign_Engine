import logging
import sys

import structlog

from app.core.redaction import redaction_processor


def configure_logging(environment: str) -> None:
    """Structured, JSON-in-production logging with correlation-id support.

    Correlation fields (request_id, import_id, campaign_id, campaign_run_id,
    message_id, worker_id) are bound per-call via structlog.contextvars, not
    declared here - see app.core.middleware for the request_id binding.
    """
    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        # Render exc_info into an "exception" string so logger.exception()
        # actually carries the traceback (previously silently dropped).
        structlog.processors.format_exc_info,
        # Last before rendering: strip credentials and mask MSISDNs from
        # every value, including the traceback text produced above.
        redaction_processor,
    ]

    if environment == "development":
        renderer = structlog.dev.ConsoleRenderer()
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )


def get_logger(**initial_values: object) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(**initial_values)
