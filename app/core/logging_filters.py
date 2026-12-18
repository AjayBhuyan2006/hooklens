import logging
import re

MASK = "***"

# Matches the secret token in "/hook/<token>" (up to the next /, ?, # or space).
_TOKEN_IN_PATH = re.compile(r"(/hook/)[^/?#\s\"]+")


def _mask(value: object) -> object:
    if isinstance(value, str):
        return _TOKEN_IN_PATH.sub(rf"\1{MASK}", value)
    return value


class TokenMaskingFilter(logging.Filter):
    """Hide webhook tokens in log records.

    uvicorn's access log prints the full request path, which would otherwise
    write every hook's secret token to the logs as '/hook/<token>'.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_mask(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: _mask(value) for key, value in record.args.items()}
        return True


def install_token_masking(logger_names: tuple[str, ...] = ("uvicorn.access",)) -> None:
    """Attach the filter to the given loggers (safe to call more than once)."""
    for name in logger_names:
        logger = logging.getLogger(name)
        if not any(isinstance(existing, TokenMaskingFilter) for existing in logger.filters):
            logger.addFilter(TokenMaskingFilter())
