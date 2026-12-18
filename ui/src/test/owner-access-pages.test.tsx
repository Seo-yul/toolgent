/**
 * 다섯 리소스 화면이 편집 목록을 따르는가 (P91 5.6·5.8절). 편집 목록에 없으면 바꾸는 단추가 선 채로 꺼지고 머리 아래 한 줄이
 * 소유자를 말한다. 목록의 행 삭제도 꺼진다. 기본 픽스처(모든 permissions 가 true)는 아무것도 막지 않는다.
 */
import { render, screen, within } from "@testing-library/react";

import { TestApp } from "@/App";
import { HttpResponse, dsPostgres, dsRedis, gatewayFixture, gatewayState, http, kbFaq, knowledgeState, server } from "./msw";

const LOCKED = {
  owner: { sub: "u-alice", name: "Alice", member: true },
  permissions: { manage: false, use: true, owner: false },
};
const LOCKED_LINE = "이 리소스의 편집할 수 있는 사람에 들어 있지 않습니다. 소유자: Alice";

describe("owner access on resource pages", () => {
  it("Gateway 상세: 편집 목록에 없으면 머리의 단추가 꺼지고 소유자를 말한다", async () => {
    gatewayState.items = [gatewayFixture(LOCKED)];
    render(<TestApp initialPath="/gateways/gw-support" />);
    expect(await screen.findByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
    expect(screen.getByTestId("edit-button")).toBeDisabled();
    expect(screen.getByTestId("redeploy-button")).toBeDisabled();
    expect(screen.getByTestId("undeploy-button")).toBeDisabled();
    expect(screen.getByTestId("delete-button")).toBeDisabled();
    // 복제는 새 리소스를 만드는 것이라 이 리소스의 편집 목록과 상관없다
    expect(screen.getByTestId("clone-button")).toBeEnabled();
    expect(screen.getByTestId("owner-access-card")).toBeInTheDocument();
  });

  it("Gateway 상세: 기본 픽스처는 단추를 막지 않고 까닭 줄도 없다", async () => {
    gatewayState.items = [gatewayFixture()];
    render(<TestApp initialPath="/gateways/gw-support" />);
    expect(await screen.findByTestId("owner-access-card")).toBeInTheDocument();
    expect(screen.getByTestId("edit-button")).toHaveAttribute("href", "/gateways/gw-support/edit");
    expect(screen.getByTestId("redeploy-button")).toBeEnabled();
    expect(screen.getByTestId("undeploy-button")).toBeEnabled();
    expect(screen.getByTestId("delete-button")).toBeEnabled();
    expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
  });

  it("Gateway 목록: 편집 목록에 없는 행은 삭제가 꺼지고 까닭을 title 로 말한다", async () => {
    gatewayState.items = [gatewayFixture(LOCKED)];
    render(<TestApp initialPath="/gateways" />);
    await screen.findByTestId("gateway-row-support");
    const trash = screen.getByTestId("row-delete-support");
    expect(trash).toBeDisabled();
    expect(trash).toHaveAttribute("title", LOCKED_LINE);
  });

  it("Knowledge Base 상세: 편집 목록에 없으면 다시 인덱싱·삭제·저장·문서 쓰기가 꺼진다", async () => {
    knowledgeState.items = [{ ...kbFaq, ...LOCKED }];
    render(<TestApp initialPath="/knowledge-bases/kb-faq" />);
    expect(await screen.findByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
    expect(screen.getByTestId("delete-button")).toBeDisabled();
    expect(screen.getByTestId("knowledge-reindex-all")).toBeDisabled();
    expect(screen.getByTestId("save-button")).toBeDisabled();
    expect(await screen.findByTestId("knowledge-doc-delete-0")).toBeDisabled();
    expect(screen.getByTestId("knowledge-doc-reindex-0")).toBeDisabled();
    expect(screen.getByTestId("knowledge-url-add")).toBeDisabled();
    expect(screen.getByTestId("owner-access-card")).toBeInTheDocument();
  });

  it("Knowledge Base 상세: 기본 픽스처는 단추를 막지 않는다", async () => {
    render(<TestApp initialPath="/knowledge-bases/kb-faq" />);
    expect(await screen.findByTestId("owner-access-card")).toBeInTheDocument();
    expect(screen.getByTestId("delete-button")).toBeEnabled();
    expect(screen.getByTestId("save-button")).toBeEnabled();
    expect(await screen.findByTestId("knowledge-doc-delete-0")).toBeEnabled();
    expect(screen.queryByTestId("manage-locked")).not.toBeInTheDocument();
  });

  it("Database 상세와 목록: 편집 목록에 없으면 확인·삭제·저장과 행 삭제가 꺼진다", async () => {
    server.use(
      http.get("/data-services", () => HttpResponse.json([{ ...dsPostgres, ...LOCKED }, dsRedis])),
      http.get("/data-services/:id", () => HttpResponse.json({ ...dsPostgres, ...LOCKED })),
    );
    const { unmount } = render(<TestApp initialPath="/data-services/ds-pg" />);
    expect(await screen.findByTestId("manage-locked")).toHaveTextContent(LOCKED_LINE);
    expect(screen.getByTestId("verify-button")).toBeDisabled();
    expect(screen.getByTestId("delete-button")).toBeDisabled();
    expect(screen.getByTestId("save-button")).toBeDisabled();
    expect(screen.getByTestId("owner-access-card")).toBeInTheDocument();
    unmount();

    render(<TestApp initialPath="/data-services" />);
    const locked = await screen.findByTestId("data-service-row-orders-db");
    expect(within(locked).getByTestId("row-delete-orders-db")).toBeDisabled();
    expect(within(screen.getByTestId("data-service-row-cache")).getByTestId("row-delete-cache")).toBeEnabled();
  });
});
