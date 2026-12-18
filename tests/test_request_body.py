"""Unit tests for read_body_limited, using a stand-in for the request object."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from fastapi import HTTPException
from starlette.requests import ClientDisconnect

from app.routers.webhook import read_body_limited


class FakeRequest:
    """Just enough of starlette's Request for read_body_limited."""

    def __init__(self, chunks: list[bytes], content_length: str | None = None) -> None:
        self.headers = {} if content_length is None else {"content-length": content_length}
        self._chunks = chunks
        self.stream_was_read = False

    async def stream(self) -> AsyncIterator[bytes]:
        self.stream_was_read = True
        for chunk in self._chunks:
            yield chunk


def read(request: FakeRequest, limit: int) -> bytes:
    return asyncio.run(read_body_limited(request, limit))  # type: ignore[arg-type]


def test_oversized_content_length_is_refused_without_reading_the_body() -> None:
    request = FakeRequest([b"x" * 11], content_length="11")

    with pytest.raises(HTTPException) as error:
        read(request, 10)

    assert error.value.status_code == 413
    assert request.stream_was_read is False


def test_body_at_the_limit_is_returned_whole() -> None:
    assert read(FakeRequest([b"abcde", b"fghij"], content_length="10"), 10) == b"abcdefghij"


def test_chunks_are_counted_when_there_is_no_content_length() -> None:
    request = FakeRequest([b"abcde", b"fghij", b"k"])

    with pytest.raises(HTTPException) as error:
        read(request, 10)

    assert error.value.status_code == 413


def test_reading_stops_as_soon_as_the_limit_is_passed() -> None:
    consumed: list[bytes] = []

    class CountingRequest(FakeRequest):
        async def stream(self) -> AsyncIterator[bytes]:
            for chunk in self._chunks:
                consumed.append(chunk)
                yield chunk

    request = CountingRequest([b"a" * 6, b"b" * 6, b"c" * 6, b"d" * 6])

    with pytest.raises(HTTPException):
        read(request, 10)

    assert len(consumed) == 2  # the 3rd and 4th chunks were never pulled in


def test_empty_body() -> None:
    assert read(FakeRequest([]), 10) == b""


def test_client_disconnect_becomes_a_400() -> None:
    class DisconnectingRequest(FakeRequest):
        async def stream(self) -> AsyncIterator[bytes]:
            yield b"partial"
            raise ClientDisconnect()

    with pytest.raises(HTTPException) as error:
        read(DisconnectingRequest([]), 100)

    assert error.value.status_code == 400
