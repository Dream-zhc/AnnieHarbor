"""One accounting row per compatible API request. Never log the payload or a credential."""

import logging
import re

logger = logging.getLogger("annie.usage")


def _count(value):
    return value if type(value) is int and value >= 0 else "?"


def record_usage(source, model, status, request_id, usage):
    """Prompt tokens already include cache reads. A missing report is not zero cost."""
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
        request_id = "?"
    logger.info(
        "model_usage source=%s model=%s status=%s request_id=%s input=%s cached=%s output=%s",
        source, model, status, request_id, _count(usage.get("prompt_tokens")),
        _count(cached), _count(usage.get("completion_tokens")),
    )
