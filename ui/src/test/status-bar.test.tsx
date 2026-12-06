import { render, screen, waitFor } from "@testing-library/react";

import { TestApp } from "@/App";
import { StatusBar } from "@/components/StatusBar";
import { NARROW_QUERY } from "@/lib/media";

import { stubMatchMedia } from "./media";
import { http, HttpResponse, record, received, server } from "./msw";
import { renderWithProviders } from "./render";

/**
 * 맨 아래 상태 줄 (P89 2절). 껍데기가 이미 받아 둔 값만 보이고 스스로는 요청을 내지 않는다. 받지 못한 값의 항목은 빠진다.
 */

/** 상태 줄에 선 항목의 글을 차례대로 읽는다. */
function items(): string[] {
  return [...screen.getByTestId("status-bar").querySelectorAll("[data-status-item]")].map((el) => el.textContent ?? "");
}

function withRelease(release: string) {
  server.use(
    http.get("/version", async ({ request }) => {
      await record(request);
      return HttpResponse.json({ api_version: "0.1.0", api_build: "0.1.0+test-api", release });
    }),
  );
}

/** 그 경로로 받은 요청의 수. `received` 의 경로는 API 접두사를 달고 있어 끝으로 견준다. */
function calls(path: string): number {
  return received.filter((r) => r.path.endsWith(path)).length;
}

describe("status bar", () => {
  it("shows only the tenant while nothing is loaded and sends no request", async () => {
    renderWithProviders(<StatusBar />);
    const bar = screen.getByTestId("status-bar");
    expect(bar.tagName).toBe("FOOTER");
    expect(items()).toEqual(["tenant: default"]);
    // 컨트롤이 없다
    expect(bar.querySelector("button, a, input, select")).toBeNull();
    await new Promise((r) => setTimeout(r, 50));
    expect(received).toEqual([]);
    expect(items()).toEqual(["tenant: default"]);
  });

  it("shows the tenant, the role, the auth mode and the product version the shell loaded", async () => {
    withRelease("1.0.0-rc2");
    render(<TestApp initialPath="/hub" />);
    await waitFor(() => expect(items()).toEqual(["tenant: default", "role: platform-admin", "auth: header", "version: 1.0.0-rc2"]));
    // 상태 줄이 있어도 껍데기의 요청은 늘지 않는다. 테넌트 목록과 판을 한 번씩만 받는다
    expect(calls("/tenants")).toBe(1);
    expect(calls("/version")).toBe(1);
  });

  it("leaves the version out when the platform reports no release", async () => {
    render(<TestApp initialPath="/hub" />);
    await waitFor(() => expect(items()).toEqual(["tenant: default", "role: platform-admin", "auth: header"]));
    await screen.findByText("0.1.0+test-api");
    expect(items()).toHaveLength(3);
  });

  it("keeps only the tenant and the version on the rail width", async () => {
    stubMatchMedia(NARROW_QUERY);
    withRelease("1.0.0-rc2");
    render(<TestApp initialPath="/hub" />);
    await waitFor(() => expect(items()).toEqual(["tenant: default", "version: 1.0.0-rc2"]));
    // 테넌트 목록을 받은 뒤에도 role 과 인증 모드는 서지 않는다
    await waitFor(() => expect(calls("/tenants")).toBe(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(items()).toEqual(["tenant: default", "version: 1.0.0-rc2"]);
  });
});
