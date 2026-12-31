/**
 * 승인자의 화면이 편집 목록을 따르는가 (P91 5.5절). 승인자는 agent:approve 와 그 Agent 의 편집 권한(manage)을 함께 가진 사람이다.
 * agent:approve 만 있고 편집 목록에 없으면 서버가 남의 평가와 대화를 403 으로 거절하므로, 화면은 묻지 않거나 오류 대신 그 까닭을
 * 적는다. 편집 목록에 있으면 지금처럼 본다.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { TestApp } from "@/App";

import { NOW, agentFeedbackState, agentFixture, agentPendingFixture, agentSessionState, agentState, apiError, evaluationGateFixture, evaluationSetFixture, evaluationState, feedbackFixture, http, othersSession, received, server } from "./msw";

const LOCKED = {
  owner: { sub: "u-alice", name: "Alice", member: true },
  permissions: { manage: false, use: true, owner: false },
};
const LOCKED_LINE = "이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다. 소유자: Alice";

describe("approver views follow the edit list", () => {
  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("피드백 탭: 편집 목록에 없으면 목록을 부르지 않는다 (%s)", async (_, locked) => {
    agentState.items = [agentFixture(locked ? LOCKED : {})];
    render(<TestApp initialPath="/agents/ag-support?tab=feedback" />);
    if (locked) {
      expect(await screen.findByTestId("feedback-forbidden")).toHaveTextContent("승인 권한이 있는 사람만 볼 수 있습니다.");
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      expect(received.some((r) => r.path.startsWith("/api/agents/ag-support/feedback"))).toBe(false);
    } else {
      expect(await screen.findByTestId("feedback-table")).toBeInTheDocument();
      expect(screen.queryByTestId("feedback-forbidden")).not.toBeInTheDocument();
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("세션 탭: 남의 대화가 403 이면 오류 대신 편집 목록의 까닭을 적는다 (%s)", async (_, locked) => {
    agentState.items = [agentFixture(locked ? LOCKED : {})];
    agentSessionState.items.push(othersSession());
    // 서버는 승인자가 아닌 사람에게 남의 대화를 not_session_owner 로 거절한다
    if (locked) server.use(http.get("/agents/:id/sessions/s-4", () => apiError(403, "not_session_owner", "not your session")));
    render(<TestApp initialPath="/agents/ag-support?tab=sessions&session=s-4" />);
    const detail = await screen.findByTestId("session-detail");
    if (locked) {
      expect(await within(detail).findByTestId("session-locked")).toHaveTextContent(LOCKED_LINE);
      expect(within(detail).queryByRole("alert")).not.toBeInTheDocument();
    } else {
      expect(await within(detail).findByTestId("session-not-readable")).toBeInTheDocument();
      await waitFor(() => expect(within(detail).getByTestId("session-turns")).toBeInTheDocument());
      expect(within(detail).queryByTestId("session-locked")).not.toBeInTheDocument();
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("세션 탭: 평가 사례로 복사는 그 Agent 의 편집 목록을 따른다 (%s)", async (_, locked) => {
    const user = userEvent.setup();
    agentState.items = [agentFixture(locked ? LOCKED : {})];
    evaluationState.sets = [evaluationSetFixture()];
    // 목의 턴 기록은 턴 t-1 하나다. 대화한 사람이 그 턴을 평가 사례로 쓰는 데 동의했다
    agentFeedbackState.items = [feedbackFixture({ id: "fb-1", session_id: "s-1", turn_id: "t-1", evaluation_use: true })];
    render(<TestApp initialPath="/agents/ag-support?tab=sessions" />);
    await user.click(await screen.findByTestId("session-row-s-1"));
    expect(await screen.findByTestId("session-turn-t-1")).toBeInTheDocument();
    if (locked) {
      expect(screen.queryByTestId("session-turn-t-1-copy")).not.toBeInTheDocument();
      // 편집 목록에 없으면 동의를 읽으러 평가 목록도 부르지 않는다
      expect(received.some((r) => r.path.startsWith("/api/agents/ag-support/feedback"))).toBe(false);
    } else {
      expect(await screen.findByTestId("session-turn-t-1-copy")).toBeInTheDocument();
    }
  });

  it("승인함: 편집 목록에 없으면 다른 사람의 세션은 결정 카드가 꺼지고, 다른 사람의 자동 실행 줄을 묻지 않는다", async () => {
    const user = userEvent.setup();
    agentState.items = [agentFixture(LOCKED)];
    // 다른 사람의 대화가 승인을 기다린다
    agentSessionState.items.push(othersSession({ status: "pending", pending_since: NOW }));
    agentSessionState.pending["s-4"] = { ...agentPendingFixture, session_id: "s-4" };
    render(<TestApp initialPath="/agents/ag-support?tab=approvals" />);
    await user.click(await screen.findByTestId("pending-session-s-4"));
    expect(await screen.findByTestId("approval-forbidden")).toHaveTextContent(
      "이 세션의 소유자이거나, agent:approve 권한이 있고 이 Agent 의 편집할 수 있는 사람에 들어 있어야 결정할 수 있습니다.",
    );
    expect(within(screen.getByTestId("approval-card")).getByTestId("decision-approve")).toBeDisabled();
    expect(received.some((r) => r.path.includes("all_users"))).toBe(false);
  });

  it("승인함: 대화할 수 있는 사람에 없으면 자기 세션의 결정 카드도 꺼지고 그 까닭을 적는다", async () => {
    const user = userEvent.setup();
    agentState.items = [agentFixture({ ...LOCKED, permissions: { manage: false, use: false, owner: false } })];
    // 목의 s-2 는 부른 사람의 세션이고 승인을 기다린다
    render(<TestApp initialPath="/agents/ag-support?tab=approvals" />);
    await user.click(await screen.findByTestId("pending-session-s-2"));
    expect(await screen.findByTestId("approval-forbidden")).toHaveTextContent("이 Agent 와 대화할 수 있는 사람에 들어 있지 않습니다.");
    expect(within(screen.getByTestId("approval-card")).getByTestId("decision-approve")).toBeDisabled();
  });

  it("평가: 편집 목록에 없으면 평가 탭이 서지 않고 세트와 실행을 읽지 않는다", async () => {
    const user = userEvent.setup();
    const base = agentFixture(LOCKED);
    // 게이트가 받아들인 실행이 배포 기록에 있다. 승인자라면 배포 기록 카드가 그 실행의 통과율을 읽는다
    agentState.items = [
      {
        ...base,
        evaluation_gate: evaluationGateFixture(),
        deploy_history: [...base.deploy_history, { ...base.deploy_history[1], id: "dh-3", revision: 3, spec_digest: "v1:r3", evaluation_run: "er-1" }],
      },
    ];
    evaluationState.sets = [evaluationSetFixture()];
    render(<TestApp initialPath="/agents/ag-support?tab=evaluation" />);
    // 주소의 평가 탭은 없는 탭이라 개요로 돌아간다
    expect(await screen.findByTestId("tab-overview")).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByTestId("tab-evaluation")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("tab-deployment"));
    expect(await screen.findByTestId("deploy-history-dh-3")).toBeInTheDocument();
    expect(received.some((r) => r.path.startsWith("/api/agents/ag-support/evaluation-sets"))).toBe(false);
  });
});

