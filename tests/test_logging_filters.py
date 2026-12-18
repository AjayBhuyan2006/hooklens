import logging

from app.core.logging_filters import TokenMaskingFilter, install_token_masking

TOKEN = "MVjLXzH7AlIuGLEK8ayStpY0kbKd-ZhVsyzHaN4gPVo"


def make_record(msg: str, args: object = None) -> logging.LogRecord:
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, msg, args, None)


def test_token_is_masked_in_uvicorn_style_access_log_arguments() -> None:
    record = make_record(
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "POST", f"/hook/{TOKEN}?x=1", "1.1", 200),
    )

    TokenMaskingFilter().filter(record)

    message = record.getMessage()
    assert TOKEN not in message
    assert '"POST /hook/***?x=1 HTTP/1.1" 200' in message


def test_token_is_masked_in_a_plain_message() -> None:
    record = make_record(f"received /hook/{TOKEN} ok")

    TokenMaskingFilter().filter(record)

    assert record.getMessage() == "received /hook/*** ok"


def test_other_paths_and_arguments_are_untouched() -> None:
    record = make_record("%s %d", ("/api/hooks/7", 200))

    assert TokenMaskingFilter().filter(record) is True
    assert record.getMessage() == "/api/hooks/7 200"


def test_filter_is_installed_on_the_uvicorn_access_logger_once() -> None:
    install_token_masking()
    install_token_masking()

    filters = logging.getLogger("uvicorn.access").filters
    assert sum(isinstance(item, TokenMaskingFilter) for item in filters) == 1
