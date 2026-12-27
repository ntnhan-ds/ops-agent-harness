import json
import logging
import sys
from typing import Any

try:
    from loguru import logger as _logger
except ImportError:
    _logger = None


def setup_simple_logger(level: str = "INFO") -> None:
    if _logger is not None:
        _logger.remove()
        _logger.add(sys.stderr, level=level, serialize=True)
    else:
        logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s")


def log_event(event: str, **fields: Any) -> None:
    # Không log token, secret, nội dung tài liệu hoặc prompt.
    if _logger is not None:
        _logger.bind(event=event, **fields).info(event)
    else:
        logging.getLogger("agent").info(json.dumps({"event": event, **fields}))
