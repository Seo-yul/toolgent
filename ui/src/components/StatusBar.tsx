import { useQuery } from "@tanstack/react-query";

import { getVersion, listMyTenants } from "@/api/resources";
import { productRelease } from "@/components/VersionBadge";
import { useT } from "@/i18n";
import { useAuthState } from "@/lib/auth";
import { useNarrowViewport } from "@/lib/media";
import { myTenantsKey, VERSION_KEY } from "@/lib/queryKeys";
import { useTenant } from "@/lib/tenant";

/*
 * 화면 맨 아래의 상태 줄 (P89 2절). 세 창(사이드바·본문·어시스턴트) 아래를 가로지르는 24px 줄이다. 왼쪽에 지금 테넌트와
 * 그 안에서의 role, 인증 모드가 서고 오른쪽 끝에 제품 판이 선다. 컨트롤은 없다.
 *
 * 껍데기가 이미 쥔 값만 보인다. 테넌트 목록은 테넌트 전환(TenantSelector)이, 판은 계정 메뉴의 빌드 표시(VersionBadge)가
 * 받아 온 캐시를 같은 키로 읽기만 하고(`enabled: false`), 여기서는 요청을 내지 않는다. 아직 받지 못한 값의 항목은 빼고
 * 그린다. 좁은 창(레일 폭)에서는 테넌트와 판만 남는다.
 */
const BAR = "flex h-6 shrink-0 items-center gap-4 bg-primary px-3 font-mono text-2xs whitespace-nowrap text-on-primary";

function Item({ label, value }: { label: string; value: string }) {
  return (
    <span className="min-w-0 truncate" data-status-item={label}>
      {label}: {value}
    </span>
  );
}

export function StatusBar() {
  const text = useT().shell.statusBar;
  const tenant = useTenant();
  const auth = useAuthState();
  const narrow = useNarrowViewport();
  const memberships = useQuery({ queryKey: myTenantsKey(auth.me?.sub ?? null), queryFn: listMyTenants, enabled: false });
  const version = useQuery({ queryKey: VERSION_KEY, queryFn: getVersion, enabled: false });
  const role = memberships.data?.find((m) => m.tenant === tenant)?.role;
  const release = productRelease(version.data);
  return (
    <footer className={BAR} data-testid="status-bar">
      <Item label={text.tenant} value={tenant} />
      {role && !narrow ? <Item label={text.role} value={role} /> : null}
      {auth.mode !== "unknown" && !narrow ? <Item label={text.auth} value={auth.mode} /> : null}
      {release ? (
        <span className="ml-auto shrink-0" data-status-item={text.version}>
          <span className="sr-only">{text.version}: </span>
          {release}
        </span>
      ) : null}
    </footer>
  );
}
