"""옛 제품 이름을 찾는 두 검사(P88 7절)가 함께 쓰는 도우미.

찾는 낱말은 조각을 이어 만든다. 그래야 이 파일과 검사 파일이 자기 자신에게 걸리지 않는다. 대소문자는
가리지 않는다.
"""

from __future__ import annotations

import re

from tests.helpers.consts import REPO

OLD = re.compile("dae" + "gam", re.IGNORECASE)
OLD_KO = "대" + "감"


def hits(text: str) -> bool:
    return bool(OLD.search(text)) or OLD_KO in text


def text_of(rel: str) -> str | None:
    """저장소 기준 경로의 글 내용. 그림 같은 바이너리와 UTF-8 이 아닌 파일은 None 이다."""
    raw = (REPO / rel).read_bytes()
    if b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
