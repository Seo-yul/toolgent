/**
 * 소유자와 권한 (P91 5.8절, D121). 여섯 종류(Agent·Gateway·MCP Server·Backend API·Database·Knowledge Base) 상세의 카드와, 허브 항목과
 * Skill 의 접근 정책 카드가 같이 쓰는 소유자 줄과 넘기기, 편집 목록에 없는 사람에게 버튼이 꺼진 까닭 한 줄이다.
 *
 * - 카드는 소유자, 편집할 수 있는 사람, Agent 면 대화할 수 있는 사람을 보인다. 넘기기와 목록 편집은 `permissions.owner`(소유자와
 *   tenant-admin)만 하고 다른 사람에게는 읽기 전용이다. 목록은 `AccessPolicyEditor` 로 고치고 사람은 테넌트 디렉터리에서 고른다.
 * - 저장과 넘기기의 답(`OwnershipOut`)은 상세 캐시의 같은 칸에 넣고 목록을 무효화한다. 그래서 버튼이 바로 새 `permissions` 를 따른다.
 * - 디렉터리(`GET /tenants/{tenant}/people`)는 developer 이상만 읽는다. 바꿀 수 있는 사람만 부른다.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { listTenantPeople, setObjectAccess, setObjectOwner, type OwnedKind } from "@/api/ownership";
import type { ObjectAction, Ownership, PersonRef } from "@/api/types";
import { AccessPolicyEditor } from "@/components/AccessPolicyEditor";
import { ErrorBody, ErrorMessage } from "@/components/ErrorMessage";
import { Button } from "@/components/ui/button";
import { Alert, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Select } from "@/components/ui/input";
import { type Messages, useT } from "@/i18n";
import { ACCESS_ROLES } from "@/lib/hubAccess";
import { OBJECT_DEFAULT_ROLE, OWNED_COLLECTION, isEmptySubjects, manageLockedText, normalizeObjectAccess, ownerName, personLabel, sameObjectAccess, type OwnedFields } from "@/lib/ownership";
import { tenantPeopleKey } from "@/lib/queryKeys";
import { useTenant } from "@/lib/tenant";

/** 테넌트의 사람 디렉터리. 바꿀 수 있는 사람(developer 이상)만 부른다. viewer 는 403 이다. */
function useTenantPeople(enabled: boolean) {
  const tenant = useTenant();
  return useQuery({ queryKey: tenantPeopleKey(tenant), queryFn: () => listTenantPeople(tenant), enabled, staleTime: 60_000 });
}

/** role 이 developer 이상인가. 소유자가 될 수 있는 사람이다 (5.3절). */
function canOwn(role: string): boolean {
  return ACCESS_ROLES.indexOf(role as (typeof ACCESS_ROLES)[number]) >= ACCESS_ROLES.indexOf("developer");
}

/** "소유자: 이름" 한 줄. 테넌트를 나간 소유자는 그 표시가 붙고, 소유자가 없으면 "-" 다. */
export function OwnerLine({ owner, testId = "owner-line" }: { owner: PersonRef | null; testId?: string }) {
  const t = useT();
  return (
    <p className="text-sm text-fg" data-testid={testId}>
      {t.detail.ownerAccessCard.owner(ownerName(t, owner) ?? "-")}
    </p>
  );
}

/**
 * "소유자 넘기기" 단추와 대화상자. 디렉터리에서 developer 이상인 멤버(지금 소유자는 빼고)를 고르고 넘긴다. 답은 onDone 이 캐시에 넣는다.
 * 넘기면 넘긴 사람은 더 바꿀 수 없을 수 있으므로 카드가 답의 `permissions` 로 다시 그린다.
 */
export function HandOver<R>({
  owner,
  handOver,
  onDone,
  testId = "hand-over",
}: {
  owner: PersonRef | null;
  handOver: (sub: string) => Promise<R>;
  onDone: (answer: R) => Promise<void> | void;
  testId?: string;
}) {
  const t = useT();
  const text = t.detail.ownerAccessCard;
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState("");
  const people = useTenantPeople(open);
  const candidates = (people.data ?? []).filter((p) => canOwn(p.role) && p.sub !== owner?.sub);
  const mutation = useMutation({
    mutationFn: () => handOver(picked),
    onSuccess: async (answer) => {
      await onDone(answer);
      setOpen(false);
    },
  });
  const close = () => {
    setOpen(false);
    mutation.reset();
  };
  const error = mutation.error ?? people.error;
  return (
    <>
      <Button
        size="sm"
        variant="secondary"
        data-testid={testId}
        onClick={() => {
          setPicked("");
          mutation.reset();
          setOpen(true);
        }}
      >
        {text.handOver}
      </Button>
      <ConfirmDialog
        open={open}
        title={text.handOver}
        description={
          <div className="flex flex-col gap-2">
            <p>{text.handOverBody}</p>
            <Select aria-label={text.people} data-testid={`${testId}-select`} value={picked} placeholder={t.shared.select} onChange={(e) => setPicked(e.target.value)}>
              {candidates.map((p) => (
                <option key={p.sub} value={p.sub}>
                  {`${p.name} · ${p.role}`}
                </option>
              ))}
            </Select>
          </div>
        }
        confirmLabel={text.handOverSubmit}
        confirmVariant="default"
        confirmDisabled={!picked}
        pending={mutation.isPending}
        error={error ? <ErrorBody error={error} /> : null}
        onConfirm={() => mutation.mutate()}
        onCancel={close}
      />
    </>
  );
}

/** 편집 목록에 없는 사람에게 버튼이 꺼진 까닭 한 줄. 상세 머리 아래에 선다. 편집할 수 있으면 그리지 않는다. */
export function ManageLockedNote({ item, className }: { item: Pick<OwnedFields, "owner" | "permissions">; className?: string }) {
  const t = useT();
  const text = manageLockedText(t, item);
  if (!text) return null;
  return (
    <p className={className ?? "text-xs text-muted"} data-testid="manage-locked">
      {text}
    </p>
  );
}

/** 읽기 전용으로 한 동작의 목록을 적는다. 비었으면 역할 규칙이다. */
function describeList(t: Messages, action: ObjectAction, item: OwnedFields): string {
  const s = item.access[action];
  const words = t.hub.access.subjects;
  if (isEmptySubjects(s)) return words.minRole(OBJECT_DEFAULT_ROLE[action]);
  const parts: string[] = [];
  if (s.people.length) parts.push(s.people.map((sub) => personLabel(t, sub, { directory: [], known: item.people })).join(", "));
  if (s.roles.length) parts.push(words.roles(s.roles.join(", ")));
  if (s.groups.length) parts.push(words.groups(s.groups.join(", ")));
  return parts.join(" · ");
}

/**
 * 여섯 종류 상세의 "소유자와 권한" 카드. exposed 는 Agent 의 외부 노출이 켜졌는가다. 켜진 Agent 의 대화 목록에 누군가 있으면 외부 주소는
 * 그 목록이 아니라 노출의 허용 그룹을 따른다고 적는다(exposure_ignores_use).
 */
export function OwnerAccessCard({ kind, item, exposed = false }: { kind: OwnedKind; item: OwnedFields & { id: string }; exposed?: boolean }) {
  const t = useT();
  const text = t.detail.ownerAccessCard;
  const tenant = useTenant();
  const queryClient = useQueryClient();
  const editable = item.permissions.owner;
  const directory = useTenantPeople(editable);
  const actions: ObjectAction[] = kind === "agent" ? ["manage", "use"] : ["manage"];
  const savedKey = JSON.stringify(item.access);
  const [draft, setDraft] = useState(() => normalizeObjectAccess(item.access));
  useEffect(() => {
    setDraft(normalizeObjectAccess(item.access));
  }, [item.id, savedKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // 답은 상세 캐시의 같은 칸에 넣는다. 목록은 무효화해 다시 읽는다
  const collection = OWNED_COLLECTION[kind];
  const apply = async (answer: Ownership) => {
    queryClient.setQueryData<OwnedFields>([collection, tenant, item.id], (old) =>
      old ? { ...old, owner: answer.owner, access: answer.access, people: answer.people, permissions: answer.permissions } : old,
    );
    await queryClient.invalidateQueries({ queryKey: [collection] });
  };
  const save = useMutation({
    // use 는 Agent 만 받는다. 다른 종류에 빈 use 를 실어도 되지만 보내지 않는 편이 422 use_unsupported 의 여지를 없앤다
    mutationFn: () => setObjectAccess(kind, item.id, kind === "agent" ? draft : { manage: draft.manage }),
    onSuccess: apply,
  });
  const changed = !sameObjectAccess(draft, normalizeObjectAccess(item.access));
  // 422 unknown_person 의 sub 를 이름으로 바꿔 보인다
  const names = useMemo(() => new Map([...(directory.data ?? []).map((p) => [p.sub, p.name] as const), ...item.people.map((p) => [p.sub, p.name] as const)]), [directory.data, item.people]);
  const labels = { manage: { title: text.lists.manage, hint: "" }, use: { title: text.lists.use, hint: "" } };

  return (
    <Card data-testid="owner-access-card">
      <CardHeader>
        <CardTitle>{text.title}</CardTitle>
        {editable ? <HandOver owner={item.owner} handOver={(sub) => setObjectOwner(kind, item.id, sub)} onDone={apply} /> : null}
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <OwnerLine owner={item.owner} />
        {kind === "agent" ? (
          <p className="text-xs text-muted" data-testid="owner-access-agent-hint">
            {text.agentHint}
          </p>
        ) : null}
        {kind === "gateway" ? (
          <p className="text-xs text-muted" data-testid="owner-access-gateway-hint">
            {text.gatewayHint}
          </p>
        ) : null}
        {editable ? (
          <form
            className="flex flex-col gap-3"
            data-testid="owner-access-form"
            onSubmit={(e) => {
              e.preventDefault();
              save.mutate();
            }}
          >
            <AccessPolicyEditor
              value={draft}
              onChange={(next) => {
                setDraft(next);
                save.reset();
              }}
              actions={actions}
              tenants={false}
              people={{ directory: directory.data ?? [], known: item.people }}
              labels={labels}
              defaultRoles={OBJECT_DEFAULT_ROLE}
              hint={text.hint}
              disabled={save.isPending}
              testId="owner-access"
            />
            {kind === "agent" && exposed && !isEmptySubjects(draft.use) ? (
              <Alert variant="warn" data-testid="owner-access-exposure">
                {text.exposureIgnoresUse}
              </Alert>
            ) : null}
            <ErrorMessage error={save.error ?? directory.error} testId="owner-access-error" names={names} />
            {save.isSuccess ? (
              <Alert variant="ok" data-testid="owner-access-saved">
                {t.shared.saved}
              </Alert>
            ) : null}
            <div className="flex justify-end">
              <Button type="submit" data-testid="owner-access-save" disabled={save.isPending || !changed}>
                {save.isPending ? t.shared.saving : t.shared.save}
              </Button>
            </div>
          </form>
        ) : (
          <>
            <dl className="grid grid-cols-[9rem_1fr] gap-y-1 text-sm" data-testid="owner-access-readonly">
              {actions.map((action) => (
                <div key={action} className="contents">
                  <dt className="text-muted">{text.lists[action]}</dt>
                  <dd data-testid={`owner-access-readonly-${action}`}>{describeList(t, action, item)}</dd>
                </div>
              ))}
            </dl>
            <p className="text-xs text-muted" data-testid="owner-access-hint">
              {text.hint}
            </p>
            {kind === "agent" && exposed && !isEmptySubjects(item.access.use) ? (
              <Alert variant="warn" data-testid="owner-access-exposure">
                {text.exposureIgnoresUse}
              </Alert>
            ) : null}
            <p className="text-xs text-muted" data-testid="owner-access-owner-only">
              {text.ownerOnly}
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}
