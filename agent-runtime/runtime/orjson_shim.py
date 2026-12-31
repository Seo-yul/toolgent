"""orjson 의 자리를 대신하는 표준 json 모듈이다. `runtime/__init__.py` 가 `sys.modules` 에 건다.

orjson 은 3.13.0(최신)까지 직렬화할 때 힙을 넘어 쓰고(CVE-2026-120506, CVE-2026-111186), 읽을 때
해시가 같은 키를 서로 바꿀 수 있다(CVE-2026-111182). Redis 체크포인터는 대화 내용을 그대로 이것에
넣으므로 이미지에 orjson 을 깔지 않는다(pyproject.toml `[tool.uv]`). 체크포인터, Postgres store,
langgraph-sdk, langsmith 가 import 하는 이름만 준다.

저장된 체크포인트를 그대로 잇고, 체크포인터가 orjson 의 거절을 보고 msgpack 으로 넘어가는 것도
같아야 한다. 그래서 문자열이 아닌 키, 64비트를 넘는 정수, 짝이 없는 서로게이트, 254 겹을 넘는
중첩은 orjson 처럼 `JSONEncodeError`(TypeError)이고, NaN 과 무한대는 null 이다.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time
from enum import Enum
from typing import Any
from uuid import UUID

__version__ = "0"

# 값은 orjson 3.12 와 같다. 아래에 없는 옵션은 쓰는 곳이 없어 받으면 거절한다
OPT_SERIALIZE_DATACLASS = 0
OPT_SERIALIZE_UUID = 0
OPT_NON_STR_KEYS = 1 << 2
OPT_SERIALIZE_NUMPY = 1 << 4
OPT_PASSTHROUGH_SUBCLASS = 1 << 8
_KNOWN = OPT_NON_STR_KEYS | OPT_SERIALIZE_NUMPY | OPT_PASSTHROUGH_SUBCLASS

_MAX_DEPTH = 254
_INT_MIN, _INT_MAX = -(2**63), 2**64 - 1

Default = Callable[[Any], Any]


class JSONEncodeError(TypeError):
    """직렬화할 수 없는 값이다."""


class JSONDecodeError(json.JSONDecodeError):
    """JSON 이 아닌 본문이다."""


class Fragment:
    """이미 직렬화한 JSON 조각이다."""

    def __init__(self, contents: bytes | str) -> None:
        self.contents = contents


def dumps(obj: Any, /, default: Default | None = None, option: int | None = None) -> bytes:
    flags = option or 0
    if flags & ~_KNOWN:
        raise JSONEncodeError(f"unsupported option {flags & ~_KNOWN}")
    plain = _plain(obj, default, flags, 0)
    try:
        text = json.dumps(plain, ensure_ascii=False, check_circular=False, separators=(",", ":"))
        return text.encode("utf-8")
    except UnicodeEncodeError as e:
        raise JSONEncodeError("str is not valid UTF-8: surrogates not allowed") from e


def loads(obj: bytes | bytearray | memoryview | str, /) -> Any:
    try:
        text = obj if isinstance(obj, str) else bytes(obj).decode("utf-8")
        return json.loads(text, parse_constant=_no_constant)
    except json.JSONDecodeError as e:
        raise JSONDecodeError(e.msg, e.doc, e.pos) from None
    except (UnicodeDecodeError, RecursionError, ValueError) as e:
        raise JSONDecodeError(str(e), "", 0) from None


def _no_constant(name: str) -> Any:
    raise ValueError(f"unexpected {name}")


def _plain(o: Any, default: Default | None, flags: int, depth: int) -> Any:
    """json.dumps 가 orjson 과 같은 본문을 내도록 str·int·float·bool·None·dict·list 로만 바꾼다."""
    if o is None or o is True or o is False or type(o) is str:
        return o
    if isinstance(o, Enum):
        return _plain(o.value, default, flags, depth)
    if (
        flags & OPT_PASSTHROUGH_SUBCLASS
        and type(o) not in (int, list, dict)
        and isinstance(o, str | int | list | dict)
        and not is_dataclass(o)
    ):
        return _default(o, default, flags, depth)
    if isinstance(o, str):
        return str.__str__(o)
    if isinstance(o, int):
        if not _INT_MIN <= o <= _INT_MAX:
            raise JSONEncodeError("Integer exceeds 64-bit range")
        return int(o)
    if type(o) is float:
        return o if math.isfinite(o) else None
    if isinstance(o, dict | list) or type(o) is tuple:
        if depth >= _MAX_DEPTH:
            raise JSONEncodeError("Recursion limit reached")
        if isinstance(o, dict):
            return {_key(k, flags): _plain(v, default, flags, depth + 1) for k, v in o.items()}
        return [_plain(v, default, flags, depth + 1) for v in o]
    if isinstance(o, datetime | date | time):
        return o.isoformat()
    if isinstance(o, UUID):
        return str(o)
    if isinstance(o, Fragment):
        return loads(o.contents)
    if is_dataclass(o) and not isinstance(o, type):
        if hasattr(o, "__dict__") and "__slots__" not in type(o).__dict__:
            attrs = vars(o)
        else:
            attrs = {f.name: getattr(o, f.name) for f in fields(o) if hasattr(o, f.name)}
        shown = {k: v for k, v in attrs.items() if not k.startswith("_")}
        return _plain(shown, default, flags, depth)
    if flags & OPT_SERIALIZE_NUMPY and type(o).__module__ == "numpy" and hasattr(o, "tolist"):
        return _plain(o.tolist(), default, flags, depth)
    return _default(o, default, flags, depth)


def _default(o: Any, default: Default | None, flags: int, depth: int) -> Any:
    if default is None or depth >= _MAX_DEPTH:
        raise JSONEncodeError(f"Type is not JSON serializable: {type(o).__name__}")
    try:
        replaced = default(o)
    except Exception as e:
        raise JSONEncodeError(f"Type is not JSON serializable: {type(o).__name__}") from e
    return _plain(replaced, default, flags, depth + 1)


def _key(k: Any, flags: int) -> str:
    if type(k) is str:
        return k
    if not flags & OPT_NON_STR_KEYS:
        raise JSONEncodeError("Dict key must be str")
    if isinstance(k, Enum):
        return _key(k.value, flags)
    if isinstance(k, str):
        return str.__str__(k)
    if k is None or isinstance(k, bool | int | float | datetime | date | time | UUID):
        plain = _plain(k, None, 0, 0)
        return plain if isinstance(plain, str) else json.dumps(plain)
    raise JSONEncodeError("Dict key must a type serializable with OPT_NON_STR_KEYS")
