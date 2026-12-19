/**
 * 소유자와 권한 (P91 5.8절). 여섯 종류 상세의 카드(소유자 줄, 나간 소유자, 넘기기, 목록 저장, 다른 사람에게는 읽기 전용, Agent 의
 * 대화 목록, Gateway 의 안내), 허브 항목과 Skill 의 소유자 줄과 `permissions.owner` 를 따르는 편집, 편집 목록에 없는 사람에게 꺼진
 * 단추와 그 까닭, 대화할 수 없는 Agent 의 채팅 탭, 대화할 Agent 가 없는 홈 챗, 새 오류 코드의 문장을 본다. 다른 다섯 종류의 꺼진
 * 단추는 owner-access-pages.test.tsx 가 본다.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { TestApp } from "@/App";

import { openHomeChat } from "./chat";
import { signInLocal } from "./localSignIn";
import { openCardMenu } from "./menu";
import {
  agentDraftFixture,
  agentFixture,
  agentState,
  apiError,
  authConfigState,
  http,
  hubItemFixture,
  hubRemote,
  hubState,
  lastExact,
  peopleState,
  server,
  skillState,
} from "./msw";
import { openSelect, selectValue } from "./select";

const ALICE = { sub: "u-alice", name: "Alice", member: true };
const LOCKED = { owner: ALICE, permissions: { manage: false, use: true, owner: false } };
const LOCKED_LINE = "이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다. 소유자: Alice";
const OWNER_ONLY = "소유자와 tenant-admin 만 바꿀 수 있습니다.";
const empty = () => ({ roles: [], groups: [], people: [] });

/** 넘기기 대화상자를 열고 받는 사람을 고른다. 후보는 developer 이상이고 지금 소유자는 빠진다. */
async function pickReceiver(user: ReturnType<typeof userEvent.setup>, testId: string, sub: string): Promise<string[]> {
  await user.click(screen.getByTestId(testId));
  await screen.findByTestId("confirm-dialog");
  expect(screen.getByTestId("confirm-submit")).toBeDisabled();
  const listbox = await openSelect(user, `${testId}-select`);
  const offered = await waitFor(() => {
    const values = within(listbox)
      .getAllByRole("option")
      .map((o) => o.getAttribute("data-value") ?? "")
      .filter(Boolean);
    if (!values.length) throw new Error("directory not loaded");
    return values;
  });
  await selectValue(user, `${testId}-select`, sub);
  return offered;
}

describe("owner and access card (six kinds)", () => {
  it("Agent: 나간 소유자에 표시가 붙고, 넘기기는 developer 이상만 후보로 두고 PUT /owner 로 넘긴다", async () => {
    const user = userEvent.setup();
    agentState.items = [agentFixture({ owner: { sub: "u-dave", name: "Dave", member: false } })];
    render(<TestApp initialPath="/agents/ag-support" />);
    const card = await screen.findByTestId("owner-access-card");
    expect(within(card).getByTestId("owner-line")).toHaveTextContent("소유자: Dave (테넌트에서 나감)");
    expect(within(card).getByTestId("owner-access-agent-hint")).toHaveTextContent("편집할 수 있는 사람은 대화도 할 수 있습니다.");

    const offered = await pickReceiver(user, "hand-over", "u-alice");
    // Bob 은 viewer 라 받을 수 없다
    expect(offered).toEqual(["u-alice", "u-carol"]);
    await user.click(screen.getByTestId("confirm-submit"));
    await waitFor(() => expect(lastExact("PUT", "/agents/ag-support/owner")?.body).toEqual({ sub: "u-alice" }));
    await waitFor(() => expect(screen.queryByTestId("confirm-dialog")).not.toBeInTheDocument());
    expect(screen.getByTestId("owner-line")).toHaveTextContent("소유자: Alice");
  });

  it("Agent: 편집 목록과 대화 목록에 사람을 넣고 PUT /access 로 저장한다", async () => {
    const user = userEvent.setup();
    render(<TestApp initialPath="/agents/ag-support" />);
    const form = await screen.findByTestId("owner-access-form");
    expect(within(form).getByTestId("owner-access-save")).toBeDisabled();
    expect(within(form).getByTestId("owner-access-hint")).toHaveTextContent("비워 두면 지금처럼 역할에 따릅니다.");

    // 편집 목록은 후보를 눌러, 대화 목록은 Enter 로 첫 후보를 넣는다
    await user.type(within(form).getByTestId("owner-access-manage-people"), "ali");
    await user.click(await within(form).findByTestId("owner-access-manage-people-option-u-alice"));
    expect(within(form).getByTestId("owner-access-manage-people-chip-u-alice")).toHaveTextContent("Alice");
    await user.type(within(form).getByTestId("owner-access-use-people"), "bob{Enter}");
    expect(within(form).getByTestId("owner-access-use-people-chip-u-bob")).toHaveTextContent("Bob");

    await user.click(within(form).getByTestId("owner-access-save"));
    expect(await screen.findByTestId("owner-access-saved")).toBeInTheDocument();
    expect(lastExact("PUT", "/agents/ag-support/access")?.body).toEqual({
      manage: { roles: [], groups: [], people: ["u-alice"] },
      use: { roles: [], groups: [], people: ["u-bob"] },
    });
  });

  it("Agent: 외부에 노출했으면 대화 목록에 사람을 넣을 때 외부 주소는 허용 그룹을 따른다고 말한다", async () => {
    const user = userEvent.setup();
    const exposure = { ...agentFixture().exposure, enabled: true, host: "support.example.com" };
    agentState.items = [agentFixture({ exposure })];
    render(<TestApp initialPath="/agents/ag-support" />);
    const form = await screen.findByTestId("owner-access-form");
    expect(screen.queryByTestId("owner-access-exposure")).not.toBeInTheDocument();
    await user.type(within(form).getByTestId("owner-access-use-people"), "bob{Enter}");
    expect(screen.getByTestId("owner-access-exposure")).toHaveTextContent("외부 주소는 대화할 수 있는 사람 목록이 아니라 외부 노출의 허용 그룹을 따릅니다.");
  });

  it("Agent: 소유자도 tenant-admin 도 아니면 목록을 읽기만 하고 넘기기가 없다", async () => {
    agentState.items = [
      agentFixture({
        owner: ALICE,
        access: { manage: { ...empty(), people: ["u-alice"] }, use: empty() },
        people: [ALICE],
        permissions: { manage: true, use: true, owner: false },
      }),
    ];
    render(<TestApp initialPath="/agents/ag-support" />);
    const card = await screen.findByTestId("owner-access-card");
    expect(within(card).queryByTestId("owner-access-form")).not.toBeInTheDocument();
    expect(within(card).queryByTestId("hand-over")).not.toBeInTheDocument();
    expect(within(card).getByTestId("owner-access-readonly-manage")).toHaveTextContent("Alice");
    // 빈 목록은 역할 규칙이다
    expect(within(card).getByTestId("owner-access-readonly-use")).toHaveTextContent("viewer 이상");
    expect(within(card).getByTestId("owner-access-owner-only")).toHaveTextContent(OWNER_ONLY);
    // 편집 목록에는 있으므로 머리의 단추는 켜져 있다
    expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
  });

  it("Gateway: 호출할 사람은 아직 정할 수 없다고 말하고 편집 목록만 보낸다", async () => {
    const user = userEvent.setup();
    render(<TestApp initialPath="/gateways/gw-support" />);
    const card = await screen.findByTestId("owner-access-card");
    expect(within(card).getByTestId("owner-access-gateway-hint")).toHaveTextContent("이 Gateway 를 호출할 수 있는 사람은 아직 정할 수 없습니다.");
    expect(within(card).getByTestId("owner-line")).toHaveTextContent("소유자: -");
    expect(within(card).queryByTestId("owner-access-use-people")).not.toBeInTheDocument();
    await user.type(within(card).getByTestId("owner-access-manage-people"), "car{Enter}");
    await user.click(within(card).getByTestId("owner-access-save"));
    expect(await screen.findByTestId("owner-access-saved")).toBeInTheDocument();
    expect(lastExact("PUT", "/gateways/gw-support/access")?.body).toEqual({ manage: { roles: [], groups: [], people: ["u-carol"] } });
  });

  it("local 모드에서는 그룹 칸이 없다", async () => {
    const user = userEvent.setup();
    authConfigState.mode = "local";
    render(<TestApp initialPath="/gateways/gw-support" />);
    await signInLocal(user);
    const form = await screen.findByTestId("owner-access-form");
    expect(within(form).getByTestId("owner-access-manage-people")).toBeInTheDocument();
    expect(within(form).queryByTestId("owner-access-manage-groups")).not.toBeInTheDocument();
  });

  it("목록에 멤버가 아닌 사람이 있으면 그 이름을 들어 거절을 말한다", async () => {
    const user = userEvent.setup();
    render(<TestApp initialPath="/gateways/gw-support" />);
    const form = await screen.findByTestId("owner-access-form");
    await user.type(within(form).getByTestId("owner-access-manage-people"), "ali{Enter}");
    // 디렉터리를 읽은 뒤 Alice 가 테넌트를 나갔다
    peopleState.items = peopleState.items.filter((p) => p.sub !== "u-alice");
    await user.click(within(form).getByTestId("owner-access-save"));
    expect(await screen.findByTestId("owner-access-error")).toHaveTextContent("이 테넌트의 멤버가 아닌 사람이 있습니다: Alice");
  });

  it("넘기기가 403 forbidden(action owner)이면 대화상자가 누가 바꿀 수 있는지 말한다", async () => {
    const user = userEvent.setup();
    server.use(http.put("/gateways/:id/owner", () => apiError(403, "forbidden", "only the owner and tenant-admins", { action: "owner" })));
    render(<TestApp initialPath="/gateways/gw-support" />);
    await screen.findByTestId("owner-access-card");
    await pickReceiver(user, "hand-over", "u-carol");
    await user.click(screen.getByTestId("confirm-submit"));
    expect(await screen.findByTestId("confirm-error")).toHaveTextContent(OWNER_ONLY);
  });
});

describe("hub item and Skill owner", () => {
  it("허브 항목: 소유자 줄과 넘기기. 넘기면 PUT /hub/{id}/owner 이고 줄이 바뀐다", async () => {
    const user = userEvent.setup();
    hubState.items = [hubItemFixture(), { ...hubRemote, owner: ALICE }];
    render(<TestApp initialPath="/hub/hub-weather?tab=access" />);
    await screen.findByTestId("access-form");
    expect(screen.getByTestId("hub-owner-line")).toHaveTextContent("소유자: Alice");
    const offered = await pickReceiver(user, "hub-hand-over", "u-carol");
    expect(offered).toEqual(["u-carol"]);
    await user.click(screen.getByTestId("confirm-submit"));
    await waitFor(() => expect(lastExact("PUT", "/hub/hub-weather/owner")?.body).toEqual({ sub: "u-carol" }));
    await waitFor(() => expect(screen.getByTestId("hub-owner-line")).toHaveTextContent("소유자: Carol"));
  });

  it("허브 항목: 게시한 항목과 platform 항목은 넘기기가 없고, 편집은 permissions.owner 를 따른다", async () => {
    const platform = hubItemFixture({ id: "hub-web-search", tenant: "", name: "web-search", kind: "platform", cluster_id: "" });
    hubState.items = [hubItemFixture(), { ...hubRemote, permissions: { ...hubRemote.permissions, owner: false } }, platform];
    // 게시한 MCP Server 의 항목은 원본의 소유자를 따르고(409 owner_follows_source), platform 항목은 소유자가 없다(422 owner_unsupported)
    for (const id of ["hub-calc", "hub-web-search"]) {
      const app = render(<TestApp initialPath={`/hub/${id}?tab=access`} />);
      await screen.findByTestId("access-form");
      expect(screen.getByTestId("hub-owner-line")).toBeInTheDocument();
      expect(screen.queryByTestId("hub-hand-over")).not.toBeInTheDocument();
      app.unmount();
    }

    render(<TestApp initialPath="/hub/hub-weather?tab=access" />);
    await screen.findByTestId("access-readonly");
    // manage 가 있어도 소유자가 아니면 목록을 읽기만 한다
    expect(screen.queryByTestId("access-form")).not.toBeInTheDocument();
    expect(screen.queryByTestId("hub-hand-over")).not.toBeInTheDocument();
    expect(screen.getByTestId("access-owner-only")).toHaveTextContent(OWNER_ONLY);
  });

  it("Skill: 소유자 줄과 넘기기, 소유자가 아니면 읽기 전용", async () => {
    const user = userEvent.setup();
    const [report, shared] = skillState.items;
    skillState.items = [{ ...report, owner: ALICE }, shared];
    const app = render(<TestApp initialPath="/skills/sk-report?tab=access" />);
    await screen.findByTestId("access-form");
    expect(screen.getByTestId("skill-owner-line")).toHaveTextContent("소유자: Alice");
    await pickReceiver(user, "skill-hand-over", "u-carol");
    await user.click(screen.getByTestId("confirm-submit"));
    await waitFor(() => expect(lastExact("PUT", "/skills/sk-report/owner")?.body).toEqual({ sub: "u-carol" }));

    app.unmount();
    skillState.items = [{ ...report, permissions: { ...report.permissions, owner: false } }, shared];
    render(<TestApp initialPath="/skills/sk-report?tab=access" />);
    await screen.findByTestId("access-readonly");
    expect(screen.queryByTestId("access-form")).not.toBeInTheDocument();
    expect(screen.queryByTestId("skill-hand-over")).not.toBeInTheDocument();
    expect(screen.getByTestId("access-owner-only")).toHaveTextContent(OWNER_ONLY);
  });
});

describe("buttons and chat follow the lists", () => {
  it("Agent 상세: 편집 목록에 없으면 바꾸는 단추가 꺼지고 소유자를 말한다", async () => {
    agentState.items = [agentFixture(LOCKED)];
    render(<TestApp initialPath="/agents/ag-support" />);
    expect(await screen.findByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
    expect(screen.getByTestId("redeploy-button")).toBeDisabled();
    expect(screen.getByTestId("publish-button")).toBeDisabled();
    expect(screen.getByTestId("undeploy-button")).toBeDisabled();
    expect(screen.getByTestId("delete-button")).toBeDisabled();
    expect(screen.getByTestId("clone-button")).toBeEnabled();
  });

  it("Agent 목록: 편집 목록에 없는 초안은 더보기의 배포와 삭제가 꺼지고 까닭을 말한다", async () => {
    const user = userEvent.setup();
    agentState.items = [agentDraftFixture(LOCKED)];
    render(<TestApp initialPath="/agents" />);
    await screen.findByTestId("agent-row-draft");
    const panel = await openCardMenu(user, "draft");
    for (const id of ["deploy-draft", "row-delete-draft"]) {
      expect(within(panel).getByTestId(id)).toBeDisabled();
      expect(within(panel).getByTestId(id)).toHaveTextContent(LOCKED_LINE);
    }
  });

  it("Agent 상세: 대화할 수 있는 사람에 없으면 채팅 탭이 꺼지고 그 까닭을 말한다", async () => {
    agentState.items = [agentFixture({ permissions: { manage: false, use: false, owner: false } })];
    render(<TestApp initialPath="/agents/ag-support?tab=chat" />);
    expect(await screen.findByTestId("tab-chat")).toBeDisabled();
    expect(screen.getByTestId("tabs-disabled-reason")).toHaveTextContent("이 Agent 와 대화할 수 있는 사람에 들어 있지 않습니다.");
    expect(screen.queryByTestId("chat-tabpanel")).not.toBeInTheDocument();
    // 소유자가 없으면 까닭 줄은 첫 문장뿐이다
    expect(screen.getByTestId("manage-locked")).toHaveTextContent(/^이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다\.$/);
  });

  it("홈 챗: 대화할 수 있는 Agent 가 없으면 고르개가 그렇게 말한다", async () => {
    const user = userEvent.setup();
    agentState.items = [];
    await openHomeChat();
    const listbox = await openSelect(user, "home-agent-select");
    await waitFor(() => expect(listbox).toHaveTextContent("대화할 수 있는 Agent 가 없습니다."));
  });
});
