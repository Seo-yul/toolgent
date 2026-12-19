/**
 * Agent 의 탭이 편집 목록을 따르는가 (P91 5.5절). 편집 목록에 없으면 정의 탭의 캔버스가 읽기 전용이 되고, 평가 탭과 자동 실행 탭의
 * 쓰는 단추가 선 채로 꺼지며 그 까닭(소유자)을 말한다. 읽기는 그대로다. 묶인 사람이 편집 목록에서 빠져 멈춘 실행 소스는 그 까닭을
 * 말한다. 머리의 단추와 채팅 탭은 owner-access-card.test.tsx 가 본다.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TestApp } from "@/App";
import { dictionary } from "@/i18n";
import { pausedReasonText } from "@/lib/runs";

import { agentFixture, agentState, evaluationCaseFixture, evaluationSetFixture, evaluationState, runsState } from "./msw";

const ko = dictionary("ko");
const LOCKED = {
  owner: { sub: "u-alice", name: "Alice", member: true },
  permissions: { manage: false, use: true, owner: false },
};
const LOCKED_LINE = "이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다. 소유자: Alice";

describe("Agent canvas follows the edit list", () => {
  it("편집 목록에 없으면 캔버스는 고르기만 받고 팔레트·인스펙터·자동 배치·저장이 꺼지며 저장 옆에 까닭을 적는다", async () => {
    agentState.items = [agentFixture(LOCKED)];
    render(<TestApp initialPath="/agents/ag-support?tab=definition" />);
    expect(await screen.findByTestId("canvas-save-reason")).toHaveTextContent(LOCKED_LINE);
    expect(screen.getByTestId("canvas-save")).toBeDisabled();
    expect(screen.getByTestId("canvas-autolayout")).toBeDisabled();
    expect(screen.getByTestId("agent-canvas")).toHaveAttribute("data-readonly", "true");
    expect(screen.getByTestId("palette-agent")).toBeDisabled();
    expect(screen.getByTestId("canvas-inspector-fieldset")).toBeDisabled();
    // 내용과 검증은 그대로 본다
    expect(screen.getByTestId("canvas-validate")).toBeEnabled();
    expect(document.querySelectorAll(".react-flow__node").length).toBeGreaterThan(0);
  });

  it("편집 목록에 있으면 캔버스를 고칠 수 있다", async () => {
    render(<TestApp initialPath="/agents/ag-support?tab=definition" />);
    await screen.findByTestId("agent-canvas");
    await waitFor(() => expect(screen.getByTestId("canvas-autolayout")).toBeEnabled());
    expect(screen.getByTestId("agent-canvas")).not.toHaveAttribute("data-readonly");
    expect(screen.getByTestId("palette-agent")).toBeEnabled();
    expect(screen.getByTestId("canvas-inspector-fieldset")).toBeEnabled();
    expect(screen.queryByTestId("canvas-save-reason")).not.toHaveTextContent(LOCKED_LINE);
  });
});

describe("evaluation tab follows the edit list", () => {
  it("편집 목록에 없으면 세트·사례·실행·게이트의 쓰는 단추가 꺼지고 목록은 그대로 보인다", async () => {
    agentState.items = [agentFixture(LOCKED)];
    evaluationState.sets = [evaluationSetFixture()];
    evaluationState.cases = [evaluationCaseFixture()];
    render(<TestApp initialPath="/agents/ag-support?tab=evaluation" />);
    expect(await screen.findByTestId("evaluation-case-ec-1")).toBeInTheDocument();
    for (const id of ["evaluation-set-create", "evaluation-set-edit", "evaluation-set-delete", "evaluation-case-ec-1-edit", "evaluation-case-ec-1-delete", "evaluation-case-add"]) {
      expect(screen.getByTestId(id)).toBeDisabled();
      expect(screen.getByTestId(id)).toHaveAttribute("title", LOCKED_LINE);
    }
    await waitFor(() => expect(screen.getByTestId("evaluation-run-start")).toHaveAttribute("title", LOCKED_LINE));
    expect(screen.getByTestId("evaluation-run-start")).toBeDisabled();
    const gate = screen.getByTestId("evaluation-gate");
    expect(within(gate).getByTestId("evaluation-gate-save")).toBeDisabled();
    expect(within(gate).getByTestId("evaluation-gate-rate")).toBeDisabled();
  });

  it("편집 목록에 있으면 단추가 켜져 있다", async () => {
    evaluationState.sets = [evaluationSetFixture()];
    evaluationState.cases = [evaluationCaseFixture()];
    render(<TestApp initialPath="/agents/ag-support?tab=evaluation" />);
    expect(await screen.findByTestId("evaluation-case-ec-1")).toBeInTheDocument();
    for (const id of ["evaluation-set-create", "evaluation-set-edit", "evaluation-case-ec-1-edit", "evaluation-case-add"]) {
      expect(screen.getByTestId(id)).toBeEnabled();
    }
    await waitFor(() => expect(screen.getByTestId("evaluation-run-start")).toBeEnabled());
    expect(within(screen.getByTestId("evaluation-gate")).getByTestId("evaluation-gate-rate")).toBeEnabled();
  });
});

describe("run sources follow the edit list", () => {
  it("편집 목록에 없으면 지금 실행과 일정·트리거의 단추가 꺼지고 까닭을 title 로 말한다", async () => {
    agentState.items = [agentFixture(LOCKED)];
    render(<TestApp initialPath="/agents/ag-support?tab=runs" />);
    await screen.findByTestId("schedule-sc-daily");
    await screen.findByTestId("trigger-tr-ci");
    const ids = [
      "run-now",
      "schedule-add",
      "schedule-sc-daily-toggle",
      "schedule-sc-daily-edit",
      "schedule-sc-daily-delete",
      "trigger-add",
      "trigger-tr-ci-rotate",
      "trigger-tr-ci-toggle",
      "trigger-tr-ci-edit",
      "trigger-tr-ci-delete",
    ];
    for (const id of ids) {
      expect(screen.getByTestId(id)).toBeDisabled();
      expect(screen.getByTestId(id)).toHaveAttribute("title", LOCKED_LINE);
    }
  });

  it("편집 목록에 있으면 단추가 켜져 있다", async () => {
    render(<TestApp initialPath="/agents/ag-support?tab=runs" />);
    await screen.findByTestId("schedule-sc-daily");
    for (const id of ["run-now", "schedule-add", "schedule-sc-daily-edit", "trigger-add"]) {
      expect(screen.getByTestId(id)).toBeEnabled();
      expect(screen.getByTestId(id)).not.toHaveAttribute("title");
    }
  });

  it("묶인 사람이 편집 목록에서 빠져 멈춘 일정은 그 까닭을 말한다 (paused_cause access)", async () => {
    const future = new Date(Date.now() + 86_400_000).toISOString();
    const source = { paused: true, paused_reason: "prerequisites_failed", paused_cause: "access", expires_at: future };
    expect(pausedReasonText(ko, source, 7)).toBe(ko.runs.pausedReason.actsAsNotEditor);
    // 원인이 없으면 전제 조건의 말 그대로다
    expect(pausedReasonText(ko, { ...source, paused_cause: null }, 7)).toBe(ko.runs.pausedReason.prerequisites);

    runsState.schedules = runsState.schedules.map((s) => (s.id === "sc-weekly" ? { ...s, paused_reason: "prerequisites_failed", paused_cause: "access" } : s));
    render(<TestApp initialPath="/agents/ag-support?tab=runs" />);
    expect(await screen.findByTestId("schedule-sc-weekly-reason")).toHaveTextContent(
      "실행 이름의 사용자가 이 Agent 의 편집할 수 있는 사람에 들어 있지 않아 멈췄습니다. 다시 시작하면 다시 시작한 사람의 이름으로 실행합니다.",
    );
  });
});
