/**
 * 주소로만 들어오는 편집 화면과 Backend API 의 다듬기가 편집 목록을 따르는가 (P91 5.6·5.8절). 편집 목록에 없으면 저장·적용이 선 채로
 * 꺼지고 머리 아래 한 줄이 소유자를 말한다. 403 을 받으러 가지 않는다. 편집 목록에 있으면 아무것도 막지 않는다.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { TestApp } from "@/App";
import { POLL_MS } from "@/lib/specJobs";

import { HttpResponse, gatewayFixture, gatewayState, http, mcpServerFixture, mcpServerState, overridesJobState, profileOrders, profilePets, server } from "./msw";
import { advanceClock, tickingClock } from "./timers";

const LOCKED = {
  owner: { sub: "u-alice", name: "Alice", member: true },
  permissions: { manage: false, use: true, owner: false },
};
const LOCKED_LINE = "이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다. 소유자: Alice";

/** bp-orders 를 편집 목록에 없는 사람이 보는 것으로 바꾼다. 상세는 한 건, 편집 화면은 목록에서 찾는다. */
function lockOrders(): void {
  const locked = { ...profileOrders, ...LOCKED };
  server.use(
    http.get("/backend-apis/bp-orders", () => HttpResponse.json(locked)),
    http.get("/backend-apis", () => HttpResponse.json([locked])),
  );
}

describe("owner access on edit pages", () => {
  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("Backend API 상세: 버전 행의 다듬기 메뉴 (%s)", async (_, locked) => {
    if (locked) lockOrders();
    render(<TestApp initialPath="/backend-apis/bp-orders" />);
    const menu = within(await screen.findByTestId("version-row-2")).getByTestId("generate-menu");
    if (locked) {
      expect(menu).toBeDisabled();
      expect(menu).toHaveAttribute("title", LOCKED_LINE);
    } else {
      expect(menu).toBeEnabled();
      expect(menu).not.toHaveAttribute("title", LOCKED_LINE);
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("Backend API 편집: 새 버전 저장과 이름 고치기 (%s)", async (_, locked) => {
    const user = userEvent.setup();
    if (locked) lockOrders();
    render(<TestApp initialPath="/backend-apis/bp-orders/edit" />);
    // 등록된 문서를 편집기로 가져와 저장할 것이 생겨야 꺼진 까닭이 편집 목록 하나다
    await user.click(await screen.findByTestId("use-registered-spec"));
    const saves = screen.getAllByTestId("save-button");
    if (locked) {
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      for (const b of saves) expect(b).toBeDisabled();
      expect(screen.queryByTestId("rename-button")).not.toBeInTheDocument();
    } else {
      expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
      for (const b of saves) expect(b).toBeEnabled();
      expect(screen.getByTestId("rename-button")).toBeInTheDocument();
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("MCP Server 편집: 저장 (%s)", async (_, locked) => {
    mcpServerState.items = [mcpServerFixture(locked ? LOCKED : {})];
    render(<TestApp initialPath="/mcp-servers/ms-calc/edit" />);
    await screen.findByTestId("mcp-server-form");
    if (locked) {
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      // 버전 목록을 다 읽은 뒤에도 꺼져 있다
      await waitFor(() => expect(screen.getByTestId("save-button")).not.toHaveAttribute("title"));
      expect(screen.getByTestId("save-button")).toBeDisabled();
    } else {
      expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
      await waitFor(() => expect(screen.getByTestId("save-button")).toBeEnabled());
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("Gateway 편집: 저장 (%s)", async (_, locked) => {
    gatewayState.items = [gatewayFixture(locked ? LOCKED : {})];
    render(<TestApp initialPath="/gateways/gw-support/edit" />);
    await screen.findByTestId("gateway-form");
    if (locked) {
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      expect(screen.getByTestId("save-button")).toBeDisabled();
    } else {
      expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
      await waitFor(() => expect(screen.getByTestId("save-button")).toBeEnabled());
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("Backend API 다듬기: 규칙 정리는 돌리되 새 버전 적용은 편집 목록을 따른다 (%s)", async (_, locked) => {
    const user = userEvent.setup();
    if (locked) server.use(http.get("/backend-apis/bp-pets", () => HttpResponse.json({ ...profilePets, ...LOCKED })));
    render(<TestApp initialPath="/backend-apis/bp-pets/versions/1/refine?mode=minify" />);
    await screen.findByTestId("refine-page");
    await user.click(screen.getByTestId("refine-run"));
    await screen.findByTestId("spec-diff");
    if (locked) {
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      expect(screen.getByTestId("apply-draft")).toBeDisabled();
    } else {
      expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
      expect(screen.getByTestId("apply-draft")).toBeEnabled();
    }
  });

  it.each([
    ["locked", true],
    ["unlocked", false],
  ])("MCP Server 제안: 제안은 받되 새 리비전 적용은 편집 목록을 따른다 (%s)", async (_, locked) => {
    tickingClock();
    const user = userEvent.setup();
    mcpServerState.items = [mcpServerFixture(locked ? LOCKED : {})];
    render(<TestApp initialPath="/mcp-servers/ms-calc/suggest" />);
    await screen.findByTestId("suggest-page");
    await user.click(screen.getByTestId("suggest-run"));
    await waitFor(() => expect(screen.getByTestId("suggest-progress")).toHaveAttribute("data-state", "running"));
    overridesJobState.finish();
    await advanceClock(POLL_MS);
    await screen.findByTestId("override-changes");
    if (locked) {
      expect(screen.getByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
      expect(screen.getByTestId("apply-suggest")).toBeDisabled();
    } else {
      expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
      expect(screen.getByTestId("apply-suggest")).toBeEnabled();
    }
  });
});
