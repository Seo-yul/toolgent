"""P90 A1: 세션의 내용을 누가 읽는가의 기반과 공유·열람 라우트.

서비스(`services/session_readers.py`)는 배포한 Agent 의 문서로 앱의 루프에서 바로 부른다. 공유의
기한과 다시 열기, 소유자만 끝내기, 열람의 기한, 읽은 사람 남기기, 그리고 소유자·열린 허락·scope 로
정하는 자격(`own`·`shared`·`inspect`·`none`)을 본다. 시각은 서비스의 `now` 를 바꿔 옮긴다. 공유
줄에는 실제 시각으로 도는 TTL 이 걸리므로, 바꾼 시각은 먼 앞날에서 시작한다.

라우트(`api/agent_chat.py` 의 공유와 열람, `api/agents.py` 의 목록과 상세)는 가짜 런타임으로 본다.
가짜 런타임의 `s1` 은 header 의 세션이고 `other` 는 `someone-else` 의 세션이다. 허락에 적는 소유자를
런타임의 세션 한 줄에서 읽는 것, 소유자만 공유를 여는 것, 잠든 Agent 에서도 공유를 끝내는 것, 사유
없이는 열지 못하는 것, 세션과 Agent 를 지우면 허락이 사라지는 것을 든다. 읽기 라우트가 내용을
누구에게 주는지는 `test_session_readers_routes.py` 가 본다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import Request

from tests.helpers.agent_runtime import DeployedAgent, deployed_agent
from tests.helpers.agent_sleep import in_app, put_to_sleep, sleepy_agent, stored
from tests.helpers.agents import agent_env, create_agent, template_for
from tests.helpers.auth import as_principal, principal_of
from tests.helpers.consts import AG
from tests.helpers.http import detail_code
from tests.helpers.runtime import (
    ADMIN_FEATURES,
    add_session_admin,
    record_call,
    replace_get,
    session_row,
)
from toolgent.auth import rbac
from toolgent.auth.object_access import ObjectAccess, ObjectSubjects
from toolgent.auth.principal import Principal
from toolgent.services.agent_runtime import AGENT_ASLEEP, APPROVER_HEADER
from toolgent.services.session_readers import (
    BY_INSPECTION,
    BY_SHARE,
    INSPECT_LIFETIME,
    NO_ACCESS,
    OWN,
    SHARE_LIFETIME,
    SessionReaders,
    is_approver,
)
from toolgent.store.agent_session_access import AGENT_SESSION_ACCESS, SessionGrant, share_key
from toolgent.store.agents import Agent

# 공유 줄의 TTL 은 실제 시각으로 돈다. 바꾼 시각이 실제 시각을 지나면 시험 도중에 줄이 지워진다
T0 = datetime(2100, 1, 1, 9, 0, 0)
REASON = "고객 문의 1234 의 답변 확인"

ALICE = principal_of("alice", rbac.VIEWER)
DEV = principal_of("dev", rbac.DEVELOPER)
VIEWER = principal_of("viewer", rbac.VIEWER)
CAROL = principal_of("carol", rbac.TENANT_ADMIN)


def test_a_share_lasts_seven_days_and_an_inspection_one_hour():
    assert (SHARE_LIFETIME, INSPECT_LIFETIME) == (timedelta(days=7), timedelta(hours=1))


class Clock:
    """서비스가 읽는 지금이다."""

    def __init__(self, readers: SessionReaders, monkeypatch: pytest.MonkeyPatch):
        self.now = T0
        monkeypatch.setattr(readers, "now", lambda: self.now)

    def forward(self, delta: timedelta) -> None:
        self.now += delta


@pytest.fixture
def readers(client) -> SessionReaders:
    return client.app.state.session_readers


@pytest.fixture
def clock(readers, monkeypatch) -> Clock:
    return Clock(readers, monkeypatch)


@pytest.fixture
def agent(client, fake_clusters, mongo) -> DeployedAgent:
    return deployed_agent(client, fake_clusters, mongo, features=ADMIN_FEATURES)


@pytest.fixture
def doc(client, agent) -> Agent:
    return stored(client, agent.id)


def _rows(mongo, **query: Any) -> list[dict[str, Any]]:
    return list(mongo[AGENT_SESSION_ACCESS].find(query))


def _share(client, doc: Agent, session_id: str, owner: str) -> SessionGrant:
    return in_app(client, client.app.state.session_readers.share, doc, session_id, owner)


def _note_read(client, doc: Agent, session_id: str, reader_sub: str, reader_name: str = "") -> None:
    readers = client.app.state.session_readers
    in_app(
        client, readers.note_read, doc, session_id, reader_sub=reader_sub, reader_name=reader_name
    )


def _access(client, doc: Agent, session_id: str, owner: str | None, user: Principal) -> str:
    readers = client.app.state.session_readers
    return in_app(client, readers.standing, doc, session_id, owner, user).access


def _inspect(client, doc: Agent, session_id: str, owner: str, reader: Principal) -> SessionGrant:
    return in_app(
        client,
        client.app.state.session_readers.inspect,
        doc,
        session_id,
        owner,
        reader_sub=reader.sub,
        reader_name="관리자",
        reason=REASON,
    )


# -- 서비스 -------------------------------------------------------------------------------------


def test_a_share_lasts_seven_days_and_a_second_share_renews_it(client, doc, mongo, clock):
    """공유는 연 때부터 7일이다. 다시 열면 끝만 늦추고 연 때와 읽은 사람은 그대로다. 공유 줄은
    세션마다 하나이고 끝나는 때에 TTL 이 지운다. 끝난 뒤에 다시 열면 새 줄로 시작한다(연 때는
    지금이고 읽은 사람은 비어 있다)."""
    grant = _share(client, doc, "s1", "alice")
    assert (grant.kind, grant.owner_sub, grant.read_by) == ("share", "alice", [])
    assert (grant.opened_at, grant.expires_at) == (T0, T0 + SHARE_LIFETIME)

    clock.forward(timedelta(hours=1))
    _note_read(client, doc, "s1", "dev", "개발자")
    clock.forward(timedelta(days=2))
    renewed = _share(client, doc, "s1", "alice")
    assert (renewed.opened_at, renewed.expires_at) == (T0, clock.now + SHARE_LIFETIME)
    assert [r.sub for r in renewed.read_by] == ["dev"]
    [row] = _rows(mongo)
    assert row["_id"] == share_key(doc.id, "s1") and row["purge_at"] == row["expires_at"]

    clock.forward(SHARE_LIFETIME + timedelta(minutes=1))
    again = _share(client, doc, "s1", "alice")
    assert (again.opened_at, again.read_by) == (clock.now, [])
    assert len(_rows(mongo)) == 1


def test_a_share_row_of_another_owner_is_replaced_not_taken_over(client, doc, mongo, clock):
    """런타임이 대는 소유자가 바뀌면 그 세션의 공유는 새 소유자의 새 줄로 시작한다. 앞 소유자의
    연 때와 읽은 사람을 이어받지 않는다."""
    _share(client, doc, "s1", "alice")
    _note_read(client, doc, "s1", "dev")
    clock.forward(timedelta(hours=1))
    grant = _share(client, doc, "s1", "bob")
    assert (grant.owner_sub, grant.opened_at, grant.read_by) == ("bob", clock.now, [])
    assert len(_rows(mongo)) == 1


def test_only_its_owner_ends_a_share(client, readers, doc, mongo, clock):
    _share(client, doc, "s1", "alice")
    assert in_app(client, readers.end_share, doc, "s1", "dev") is False
    assert _access(client, doc, "s1", "alice", DEV) == BY_SHARE
    assert in_app(client, readers.end_share, doc, "s1", "alice") is True
    assert _rows(mongo) == []
    assert _access(client, doc, "s1", "alice", DEV) == NO_ACCESS
    assert in_app(client, readers.end_share, doc, "s1", "alice") is False


def test_an_open_share_is_read_by_approvers_until_it_ends(client, readers, doc, clock):
    """열린 공유는 그 테넌트의 `agent:approve` 가 읽는다. viewer 는 읽지 못하고, 소유자는 공유의
    끝과 읽은 사람을 본다. 끝난 공유는 TTL 이 지우기 전에도 아무에게도 열려 있지 않다."""
    _share(client, doc, "s1", "alice")
    assert _access(client, doc, "s1", "alice", DEV) == BY_SHARE
    assert _access(client, doc, "s1", "alice", CAROL) == BY_SHARE
    assert _access(client, doc, "s1", "alice", VIEWER) == NO_ACCESS
    # 공유와 열람 기록은 소유자의 것이다
    assert in_app(client, readers.standing, doc, "s1", "alice", DEV).share is None
    mine = in_app(client, readers.standing, doc, "s1", "alice", ALICE)
    assert (mine.access, mine.inspections) == (OWN, ())
    assert mine.share is not None and mine.share.expires_at == T0 + SHARE_LIFETIME

    clock.forward(SHARE_LIFETIME)
    assert _access(client, doc, "s1", "alice", DEV) == NO_ACCESS
    assert in_app(client, readers.standing, doc, "s1", "alice", ALICE).share is None


def _edited_by(doc: Agent, *people: str, owner: str | None = None) -> Agent:
    """편집 목록이 people 만 이름 댄 같은 Agent 다."""
    access = ObjectAccess(manage=ObjectSubjects(people=list(people)))
    return doc.model_copy(update={"access": access, "owner": owner})


def test_a_share_is_read_by_approvers_who_may_edit_the_agent(client, doc, clock):
    """공유를 읽는 승인자는 `agent:approve` 와 그 Agent 의 manage 를 함께 가진 사람이다 (P91
    5.5절). 편집 목록이 다른 사람만 이름 대면 developer 는 읽지 못한다. 이름 댄 developer, 소유자,
    tenant-admin 은 읽는다. 편집 목록에 든 viewer 는 승인 scope 가 없어 읽지 못한다. 열람은
    `agent:inspect` 그대로다."""
    _share(client, doc, "s1", "alice")
    _inspect(client, doc, "s2", "alice", CAROL)
    others = _edited_by(doc, "bob")
    assert _access(client, others, "s1", "alice", DEV) == NO_ACCESS
    assert _access(client, _edited_by(doc, "dev"), "s1", "alice", DEV) == BY_SHARE
    assert _access(client, _edited_by(doc, "bob", owner="dev"), "s1", "alice", DEV) == BY_SHARE
    assert _access(client, others, "s1", "alice", CAROL) == BY_SHARE
    assert _access(client, _edited_by(doc, "viewer"), "s1", "alice", VIEWER) == NO_ACCESS
    assert _access(client, others, "s2", "alice", CAROL) == BY_INSPECTION
    assert is_approver(DEV, doc) and not is_approver(DEV, others)


def test_an_inspection_opens_for_its_reader_alone_for_an_hour(client, readers, doc, mongo, clock):
    """열람은 연 사람에게만 1시간이다. scope 는 읽을 때마다 다시 보므로 역할을 잃으면 남은 시간도
    잃는다. 기록은 끝난 뒤에도 소유자에게 남고 TTL 이 지우지 않는다."""
    grant = _inspect(client, doc, "s2", "alice", CAROL)
    assert (grant.kind, grant.reader_sub, grant.reader_name) == ("inspect", "carol", "관리자")
    assert (grant.reason, grant.expires_at) == (REASON, T0 + INSPECT_LIFETIME)
    [row] = _rows(mongo)
    assert "purge_at" not in row and "read_by" not in row

    assert _access(client, doc, "s2", "alice", CAROL) == BY_INSPECTION
    assert _access(client, doc, "s2", "alice", principal_of("dave", rbac.TENANT_ADMIN)) == NO_ACCESS
    assert _access(client, doc, "s2", "alice", principal_of("carol", rbac.DEVELOPER)) == NO_ACCESS
    # 다른 세션은 열리지 않는다
    assert _access(client, doc, "s1", "alice", CAROL) == NO_ACCESS

    clock.forward(INSPECT_LIFETIME)
    assert _access(client, doc, "s2", "alice", CAROL) == NO_ACCESS
    mine = in_app(client, readers.standing, doc, "s2", "alice", ALICE)
    assert [(g.reader_sub, g.reason) for g in mine.inspections] == [("carol", REASON)]


def test_nobody_reads_when_the_owner_is_unknown_or_differs_from_the_grant(client, doc, clock):
    """소유자를 모르면 아무도 읽지 못한다. 허락에 적힌 소유자가 런타임이 대는 소유자와 다르면 그
    허락은 쓰지 않는다."""
    _share(client, doc, "s1", "alice")
    _inspect(client, doc, "s1", "alice", CAROL)
    for user in (ALICE, DEV, CAROL):
        assert _access(client, doc, "s1", None, user) == NO_ACCESS
        assert _access(client, doc, "s1", "mallory", user) == NO_ACCESS
    # 공유와 열람이 함께 열려 있으면 소유자가 연 공유로 읽는다
    assert _access(client, doc, "s1", "alice", CAROL) == BY_SHARE


def test_a_grant_opens_only_in_its_own_tenant(client, doc, clock):
    """허락은 그 Agent 의 테넌트 안에서만 찾는다. 모든 scope 를 가진 platform-admin 도 다른 테넌트의
    같은 id 로는 그 허락으로 읽지 못한다."""
    _share(client, doc, "s1", "alice")
    root = principal_of("root", rbac.PLATFORM_ADMIN, tenant=rbac.ALL_TENANTS)
    assert _access(client, doc, "s1", "alice", root) == BY_SHARE
    elsewhere = doc.model_copy(update={"tenant": "elsewhere"})
    assert _access(client, elsewhere, "s1", "alice", root) == NO_ACCESS


def test_access_of_answers_for_every_row_of_a_list(client, readers, doc, clock):
    _share(client, doc, "s1", "alice")
    owners = {"s1": "alice", "s2": "dev", "s3": None, "s4": "bob"}
    standings = in_app(client, readers.access_of, doc, owners, DEV)
    assert {sid: (s.access, s.until) for sid, s in standings.items()} == {
        "s1": (BY_SHARE, T0 + SHARE_LIFETIME),
        "s2": (OWN, None),
        "s3": (NO_ACCESS, None),
        "s4": (NO_ACCESS, None),
    }
    assert in_app(client, readers.access_of, doc, {}, DEV) == {}


def test_a_reader_by_grant_reads_until_the_end_of_that_grant(client, readers, doc, clock):
    """허락으로 읽는 사람의 자격에는 그 허락의 끝이 실린다. 열람이 여럿 열려 있으면 가장 늦게
    끝나는 것이다. 소유자와 읽지 못하는 사람에게는 끝이 없다."""
    _inspect(client, doc, "s2", "alice", CAROL)
    clock.forward(timedelta(minutes=10))
    _inspect(client, doc, "s2", "alice", CAROL)
    standing = in_app(client, readers.standing, doc, "s2", "alice", CAROL)
    assert (standing.access, standing.until) == (
        BY_INSPECTION,
        T0 + timedelta(minutes=10) + INSPECT_LIFETIME,
    )
    assert in_app(client, readers.standing, doc, "s2", "alice", ALICE).until is None
    assert in_app(client, readers.standing, doc, "s2", "alice", DEV).until is None


def test_a_grant_alone_names_its_reader_without_the_runtime(client, readers, doc, clock):
    """세션 파일처럼 런타임에 소유자를 묻지 않는 읽기는 허락에 적힌 소유자로 자격을 정한다.
    소유자 자신과 허락이 없는 사람은 `none` 이다. 끝난 허락은 쓰지 않는다."""
    assert in_app(client, readers.granted_standing, doc, "s1", DEV).access == NO_ACCESS
    _share(client, doc, "s1", "alice")
    assert in_app(client, readers.granted_standing, doc, "s1", DEV).access == BY_SHARE
    assert in_app(client, readers.granted_standing, doc, "s1", ALICE).access == NO_ACCESS
    assert in_app(client, readers.granted_standing, doc, "s1", VIEWER).access == NO_ACCESS
    _inspect(client, doc, "s2", "alice", CAROL)
    assert in_app(client, readers.granted_standing, doc, "s2", CAROL).access == BY_INSPECTION
    assert in_app(client, readers.granted_standing, doc, "s2", DEV).access == NO_ACCESS
    clock.forward(SHARE_LIFETIME)
    assert in_app(client, readers.granted_standing, doc, "s1", DEV).access == NO_ACCESS
    assert in_app(client, readers.granted_standing, doc, "s2", CAROL).access == NO_ACCESS


def test_a_reader_is_noted_once_and_only_on_an_open_share(client, readers, doc, mongo, clock):
    _note_read(client, doc, "s1", "dev", "개발자")
    assert _rows(mongo) == []
    _share(client, doc, "s1", "alice")
    for minutes in (1, 5):
        clock.forward(timedelta(minutes=minutes))
        _note_read(client, doc, "s1", "dev", "개발자")
    _note_read(client, doc, "s1", "carol")
    share = in_app(client, readers.standing, doc, "s1", "alice", ALICE).share
    assert [(r.sub, r.name, r.at) for r in share.read_by] == [
        ("dev", "개발자", T0 + timedelta(minutes=1)),
        ("carol", "", T0 + timedelta(minutes=6)),
    ]
    clock.forward(SHARE_LIFETIME)
    _note_read(client, doc, "s1", "late")
    assert len(_rows(mongo)[0]["read_by"]) == 2


# -- 라우트 -------------------------------------------------------------------------------------


def _session_url(agent: DeployedAgent, sid: str, tail: str = "") -> str:
    return f"{agent.url}/sessions/{sid}{tail}"


def _span(body: dict[str, Any]) -> timedelta:
    opened, ends = (datetime.fromisoformat(body[k]) for k in ("opened_at", "expires_at"))
    return ends - opened


def _ownerless_sessions(runtime) -> None:
    """세션 상세가 소유자를 대지 않게 바꾼다."""

    async def session(sid: str, request: Request):
        record_call(runtime, request)
        row = session_row(sid, "header")
        del row["user_sub"]
        return {"session": row, "messages": [], "pending": False}

    replace_get(runtime, "/sessions/{sid}", session)


def test_the_owner_shares_a_session_and_ends_the_share(client, agent, mongo):
    """소유자가 공유를 열면 7일이고 세션 상세에 그 공유가 붙는다. 소유자는 런타임의 가벼운 읽기로
    묻고 승인자 헤더를 싣지 않는다. 다시 열면 같은 줄의 끝만 늦춘다. 끝내면 사라지고, 끝낼 공유가
    없으면 404 다. 모두 감사에 남는다."""
    mongo["audit_events"].delete_many({})
    r = client.put(_session_url(agent, "s1", "/share"))
    assert r.status_code == 200, r.text
    share = r.json()
    assert set(share) == {"opened_at", "expires_at", "read_by"}
    assert (_span(share), share["read_by"]) == (SHARE_LIFETIME, [])
    call = agent.runtime.state.calls[-1]
    assert (call["path"], call["params"]) == (
        "/sessions/s1",
        {"user_sub": "header", "view": "progress"},
    )
    assert APPROVER_HEADER.lower() not in call["headers"]

    detail = client.get(_session_url(agent, "s1")).json()
    assert detail["session"]["access"] == OWN
    assert (detail["share"], detail["inspections"]) == (share, [])
    progress = client.get(_session_url(agent, "s1"), params={"view": "progress"}).json()
    assert progress["share"] == share

    renewed = client.put(_session_url(agent, "s1", "/share")).json()
    assert renewed["opened_at"] == share["opened_at"]
    assert renewed["expires_at"] >= share["expires_at"]
    assert len(_rows(mongo)) == 1

    assert client.delete(_session_url(agent, "s1", "/share")).status_code == 204
    assert client.get(_session_url(agent, "s1")).json()["share"] is None
    assert detail_code(client.delete(_session_url(agent, "s1", "/share"))) == (404, "not_found")
    rows = [(e["action"], e["result"]) for e in mongo["audit_events"].find({}).sort("ts", 1)]
    assert rows[:3] == [
        ("share_agent_session", "ok"),
        ("share_agent_session", "ok"),
        ("end_agent_session_share", "ok"),
    ]
    # 끝내지 못한 끝내기는 오류 행으로 남는다
    assert rows[3][1] == "error" and rows[3][0].endswith("/sessions/s1/share")


def test_only_the_owner_opens_and_ends_a_share(client, agent, mongo):
    """남의 세션은 `agent:approve` 가 있어도 공유하지 못한다. 소유자는 요청이 아니라 런타임의 세션
    한 줄에서 온다. 남의 공유를 끝내려 하면 없는 공유와 같이 404 이고 공유는 그대로다."""
    assert detail_code(client.put(_session_url(agent, "other", "/share"))) == (
        403,
        "not_session_owner",
    )
    assert _rows(mongo) == []
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(_session_url(agent, "other", "/share")).status_code == 200
    [row] = _rows(mongo)
    assert (row["owner_sub"], row["session_id"], row["tenant"]) == (
        "someone-else",
        "other",
        "default",
    )
    assert detail_code(client.delete(_session_url(agent, "other", "/share"))) == (404, "not_found")
    assert len(_rows(mongo)) == 1

    assert detail_code(client.put(_session_url(agent, "missing", "/share"))) == (
        404,
        "session_not_found",
    )
    _ownerless_sessions(agent.runtime)
    assert detail_code(client.put(_session_url(agent, "s1", "/share"))) == (
        403,
        "not_session_owner",
    )
    assert client.put(f"{AG}/nope/sessions/s1/share").status_code == 404


def test_lists_and_details_carry_the_callers_access(client, agent):
    """세션 목록의 줄과 세션 상세에 부른 사람의 자격이 붙는다. 공유와 열람 기록은 소유자의 답에만
    있다."""
    owners = {"s1": "header", "other": "someone-else", "s3": "third"}

    async def sessions(request: Request):
        record_call(agent.runtime, request)
        return {"sessions": [session_row(sid, owner) for sid, owner in owners.items()]}

    replace_get(agent.runtime, "/sessions", sessions)
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(_session_url(agent, "other", "/share")).status_code == 200

    listed = client.get(f"{agent.url}/sessions", params={"all_users": True}).json()["sessions"]
    by_id = {s["session_id"]: s for s in listed}
    assert {sid: s["access"] for sid, s in by_id.items()} == {
        "s1": OWN,
        "other": BY_SHARE,
        "s3": NO_ACCESS,
    }
    # 읽지 못하는 세션의 줄에는 제목이 없고, 허락으로 읽는 줄에는 그 허락의 끝이 있다
    assert by_id["s3"]["title"] is None and by_id["other"]["title"] == "환불 문의"
    assert by_id["s1"]["access_until"] is None and by_id["other"]["access_until"]
    with as_principal(client, "dev", rbac.DEVELOPER, name="개발자"):
        detail = client.get(_session_url(agent, "other")).json()
    assert detail["session"]["access"] == BY_SHARE
    assert detail["session"]["access_until"] == by_id["other"]["access_until"]
    assert (detail["share"], detail["inspections"]) == (None, [])
    with as_principal(client, "someone-else", rbac.VIEWER):
        detail = client.get(_session_url(agent, "other")).json()
    assert detail["session"]["access"] == OWN and detail["session"]["access_until"] is None
    assert [(r["sub"], r["name"]) for r in detail["share"]["read_by"]] == [("dev", "개발자")]


def test_a_sleeping_agent_refuses_a_new_share_and_lets_one_end(client, fake_clusters, mongo):
    """공유를 열려면 런타임에 소유자를 물어야 하므로 잠든 Agent 는 409 agent_asleep 이다. 끝내기는
    묻지 않으므로 잠들어 있어도 된다."""
    agent = sleepy_agent(client, fake_clusters, mongo)
    assert client.put(_session_url(agent, "s1", "/share")).status_code == 200
    put_to_sleep(client, agent)
    assert detail_code(client.put(_session_url(agent, "s1", "/share"))) == (409, AGENT_ASLEEP)
    assert detail_code(
        client.post(_session_url(agent, "other", "/inspect"), json={"reason": REASON})
    ) == (409, AGENT_ASLEEP)
    assert client.delete(_session_url(agent, "s1", "/share")).status_code == 204
    assert _rows(mongo) == []


def test_an_admin_opens_another_persons_session_with_a_reason(client, agent, mongo):
    """`agent:inspect` 가 사유를 적으면 남의 세션이 그 사람에게 1시간 열린다. 연 사람의 이름과
    앞뒤 공백을 뗀 사유가 남고, 세션 소유자의 상세에 그 기록이 붙는다."""
    mongo["audit_events"].delete_many({})
    with as_principal(client, "carol", rbac.TENANT_ADMIN, name="김 관리자"):
        r = client.post(_session_url(agent, "other", "/inspect"), json={"reason": f" {REASON} "})
        assert r.status_code == 201, r.text
        opened = r.json()
        assert client.get(_session_url(agent, "other")).json()["session"]["access"] == BY_INSPECTION
    assert (opened["reader_sub"], opened["reader_name"], opened["reason"]) == (
        "carol",
        "김 관리자",
        REASON,
    )
    assert _span(opened) == INSPECT_LIFETIME
    [row] = _rows(mongo)
    assert (row["kind"], row["owner_sub"]) == ("inspect", "someone-else")
    opening, reading = mongo["audit_events"].find({}).sort("ts", 1)
    assert (opening["action"], reading["action"]) == ("inspect_agent_session", "get_agent_session")
    assert opening["path_params"] == {"agent_id": agent.id, "session_id": "other"}

    with as_principal(client, "someone-else", rbac.VIEWER):
        detail = client.get(_session_url(agent, "other")).json()
    assert (detail["session"]["access"], detail["inspections"]) == (OWN, [opened])
    # 다른 관리자에게는 열리지 않았고, 열람 기록도 소유자에게만 보인다
    detail = client.get(_session_url(agent, "other")).json()
    assert (detail["session"]["access"], detail["inspections"]) == (NO_ACCESS, [])


def test_an_inspection_needs_the_scope_a_reason_and_another_persons_session(client, agent, mongo):
    url = _session_url(agent, "other", "/inspect")
    with as_principal(client, "dev", rbac.DEVELOPER):
        r = client.post(url, json={"reason": REASON})
    assert r.status_code == 403 and r.json()["detail"]["scope"] == "agent:inspect"
    for body in ({}, {"reason": ""}, {"reason": "   "}, {"reason": "가" * 501}):
        assert client.post(url, json=body).status_code == 422, body
    assert client.post(url, json={"reason": REASON, "owner_sub": "header"}).status_code == 422
    # 자기 세션은 열람의 대상이 아니다
    own = client.post(_session_url(agent, "s1", "/inspect"), json={"reason": REASON})
    assert detail_code(own) == (422, "invalid_value")
    missing = client.post(_session_url(agent, "missing", "/inspect"), json={"reason": REASON})
    assert detail_code(missing) == (404, "session_not_found")
    _ownerless_sessions(agent.runtime)
    assert detail_code(client.post(url, json={"reason": REASON})) == (403, "not_session_owner")
    # 500자는 길이 검사를 지나 소유자 검사에서 멈춘다
    assert detail_code(client.post(url, json={"reason": "가" * 500})) == (403, "not_session_owner")
    assert _rows(mongo) == []


def test_deleting_the_session_or_the_agent_removes_its_grants(client, agent, mongo):
    add_session_admin(agent.runtime)
    assert client.put(_session_url(agent, "s1", "/share")).status_code == 200
    assert client.put(_session_url(agent, "s2", "/share")).status_code == 200
    r = client.post(_session_url(agent, "other", "/inspect"), json={"reason": REASON})
    assert r.status_code == 201, r.text

    assert client.delete(_session_url(agent, "s1")).status_code == 200
    assert sorted(row["session_id"] for row in _rows(mongo)) == ["other", "s2"]
    assert client.delete(agent.url).status_code == 200
    assert _rows(mongo) == []


def test_deleting_a_draft_removes_its_grants(client, mongo):
    """배포한 적 없는 draft 의 삭제도 그 Agent 의 허락을 지운다. 배포를 내린 뒤에 남은 허락이
    이 길로 지워진다."""
    _cid, ds, gw = agent_env(client, mongo)
    made = create_agent(client, template_for(gw, ds)).json()
    draft = stored(client, made["id"])
    _share(client, draft, "s1", "alice")
    _inspect(client, draft, "s2", "alice", CAROL)
    assert len(_rows(mongo, agent_id=made["id"])) == 2
    assert client.delete(f"{AG}/{made['id']}").status_code == 200
    assert _rows(mongo, agent_id=made["id"]) == []
