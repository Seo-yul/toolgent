"""orjson 의 자리를 대신하는 모듈이 체크포인터가 기대는 orjson 의 동작을 지키는지 본다. 기대값은
orjson 3.12.0 이 낸 것이다."""

from __future__ import annotations

import enum
import math
import uuid
from collections import namedtuple
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from importlib.metadata import PackageNotFoundError, version

import pytest
from langgraph.checkpoint.redis.jsonplus_redis import JsonPlusRedisSerializer

from runtime import orjson_shim as shim


class Color(enum.Enum):
    RED = 1


@dataclass
class Point:
    x: int
    _hidden: int = 0


@dataclass
class Partial:
    x: int
    unset: int = field(init=False)


class Secret(str):
    pass


Pair = namedtuple("Pair", "a b")


def _nested(levels: int) -> list:
    out: list = []
    for _ in range(levels - 1):
        out = [out]
    return out


def test_the_libraries_use_the_shim_and_orjson_is_not_installed() -> None:
    import langgraph.checkpoint.redis.base as base
    import langgraph_sdk.errors as sdk_errors

    assert base.orjson is shim and sdk_errors.orjson is shim
    with pytest.raises(PackageNotFoundError):
        version("orjson")


@pytest.mark.parametrize(
    ("value", "body"),
    [
        ({"a": [1, 2.5, True, None], "b": ()}, b'{"a":[1,2.5,true,null],"b":[]}'),
        ("\u2028é/\x00", '"\u2028é/\\u0000"'.encode()),
        ([math.nan, math.inf], b"[null,null]"),
        (2**64 - 1, b"18446744073709551615"),
        (Color.RED, b"1"),
        (Point(1), b'{"x":1}'),
        (Partial(1), b'{"x":1}'),
        (uuid.UUID(int=1), b'"00000000-0000-0000-0000-000000000001"'),
        (datetime(2026, 1, 1, tzinfo=UTC), b'"2026-01-01T00:00:00+00:00"'),
        (date(2026, 1, 1), b'"2026-01-01"'),
        (shim.Fragment(b'{"a":1}'), b'{"a":1}'),
    ],
)
def test_dumps(value: object, body: bytes) -> None:
    assert shim.dumps(value) == body


@pytest.mark.parametrize(
    "value", [{1: 2}, 2**64, -(2**63) - 1, "\ud800", {1, 2}, b"x", Pair(1, 2), _nested(255)]
)
def test_dumps_refuses_what_orjson_refuses(value: object) -> None:
    with pytest.raises(shim.JSONEncodeError):
        shim.dumps(value)


def test_dumps_calls_default_and_writes_other_keys_when_asked() -> None:
    assert shim.dumps([{1, 2}, Pair(1, 2)], default=lambda _: {"d": 1}) == b'[{"d":1},{"d":1}]'
    keys = {None: 1, True: 2, 1.5: 3, 7: 4}
    body = shim.dumps(keys, option=shim.OPT_NON_STR_KEYS)
    assert body == b'{"null":1,"true":2,"1.5":3,"7":4}'
    assert len(shim.dumps(_nested(254))) == 508
    with pytest.raises(shim.JSONEncodeError):
        shim.dumps({}, option=1)  # OPT_INDENT_2


def test_a_subclass_goes_to_default_when_asked() -> None:
    """langsmith 는 이 옵션으로 비밀 문자열을 자기 default 에 넘겨 가린다."""
    value = {"key": Secret("s3cret"), "color": Color.RED, "n": 1}
    body = shim.dumps(value, default=lambda _: "***", option=shim.OPT_PASSTHROUGH_SUBCLASS)
    assert body == b'{"key":"***","color":1,"n":1}'
    assert shim.dumps(value) == b'{"key":"s3cret","color":1,"n":1}'


def test_loads() -> None:
    for body in ('{"a":1}', b'{"a":1}', bytearray(b'{"a":1}'), memoryview(b'{"a":1}')):
        assert shim.loads(body) == {"a": 1}
    for bad in ("", "NaN", "\ufeff1", b"\xff", "[" * 100_000):
        with pytest.raises(shim.JSONDecodeError):
            shim.loads(bad)


def test_the_checkpointer_still_falls_back_to_msgpack() -> None:
    serde = JsonPlusRedisSerializer()
    assert serde.dumps_typed({"a": [["x" * 100, 1]]})[0] == "json"
    for value in ({1: "a"}, {"a": [b"x"]}):
        kind, data = serde.dumps_typed(value)
        assert kind == "msgpack"
        assert serde.loads_typed((kind, data)) == value
