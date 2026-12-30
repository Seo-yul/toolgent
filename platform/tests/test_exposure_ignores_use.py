"""노출한 Agent 의 대화 목록 경고 (P91 5.5절). 외부 주소는 노출의 허용 그룹을 따르므로 대화 목록이
누군가를 이름 대면 상태가 `exposure_ignores_use` 를 싣는다. 데이터베이스 없이 실제 문서 모델로
돈다."""

from __future__ import annotations

import asyncio

import pytest

from tests.helpers.docs import agent_doc
from tests.test_turn_token_warnings import _settings, _view
from toolgent.auth.object_access import ObjectAccess, ObjectSubjects
from toolgent.services.agent_status import EXPOSURE_IGNORES_USE, exposure_ignores_use
from toolgent.store.exposure import AgentExposure

NAMED = ObjectAccess(use=ObjectSubjects(people=["user-bob"]))
# 편집 목록만 이름 대면 대화 목록은 비어 있다. 외부 주소와 겹치는 것은 대화 목록이다
EDITORS = ObjectAccess(manage=ObjectSubjects(groups=["team-a"]))


@pytest.mark.parametrize(
    ("enabled", "access", "warns"),
    [
        (True, NAMED, True),
        (True, ObjectAccess(use=ObjectSubjects(roles=["developer"])), True),
        (True, ObjectAccess(), False),
        (True, EDITORS, False),
        (False, NAMED, False),
    ],
)
def test_an_exposed_agent_whose_chat_list_names_anyone_warns(enabled, access, warns):
    doc = agent_doc(state="deployed", exposure=AgentExposure(enabled=enabled), access=access)
    assert exposure_ignores_use(doc) is warns
    out = asyncio.run(_view(_settings()).finish(doc, {"warnings": [], "phase": None}))
    codes = [w.split(":", 1)[0] for w in out["warnings"]]
    assert (EXPOSURE_IGNORES_USE in codes) is warns
