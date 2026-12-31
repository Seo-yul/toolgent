import { useId, useState, type KeyboardEvent, type ReactNode } from "react";

import { HUB_ACTIONS, type HubAccess, type PersonRef, type TenantPerson } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Input, Label, Select } from "@/components/ui/input";
import { useT } from "@/i18n";
import { useAuthState } from "@/lib/auth";
import { ACCESS_ROLES, DEFAULT_MIN_ROLE } from "@/lib/hubAccess";
import { personLabel } from "@/lib/ownership";
import { cn } from "@/lib/utils";

/**
 * 허브 항목 접근 정책 편집기 (docs/guide/hub-gateway.md 7절, D23). view / consume / manage 세 줄이고 줄마다
 * 테넌트(칩 입력 + `*` 체크), role 최소값(셀렉트 하나. 서버는 목록을 받지만 UI 는 `roles: [값]` 으로 보낸다),
 * Okta 그룹(칩 입력)이다. 허브 상세의 정책 폼, 게시 다이얼로그, 외부 MCP 등록 폼이 같이 쓴다.
 *
 * - 경계를 넓히는 저장(테넌트 추가, `*`)은 hub:share 라 platform-admin 만 한다. canShare 가 거짓이면 추가만
 *   막고 이미 있는 칩은 뺄 수 있다(좁히기는 manage 만으로 된다).
 * - internal·published 항목은 다른 테넌트에 열 수 없다(422 cross_tenant_unsupported). crossTenant 가 거짓이면
 *   테넌트 줄 전체가 비활성이다.
 * - Skill(D64)도 같은 정책을 쓴다. 동작의 뜻(labels), 넓히는 scope(shareScope), 항목을 가진 테넌트를 부르는 말(ownerLabel)이
 *   다르고, manage 는 소유 테넌트 밖으로 열지 못해 tenantActions 에 없는 동작은 테넌트 칸 대신 그 사실을 적는다.
 * - local 모드의 사람에게는 그룹이 없어 그룹은 누구도 고르지 못한다. 그래서 local 모드에서는 그룹 칸을 숨긴다. 이미 저장된
 *   그룹은 그 줄에 칩으로 보이고 뺄 수만 있으며, 그 까닭을 아래에 적는다(`<testId>-groups-unused`).
 * - 여섯 종류의 접근 기록(P91 5.2절)도 이 편집기로 고친다. 줄은 manage(와 Agent 의 use)이고(actions), 테넌트 칸이 없으며
 *   (tenants=false), 테넌트 칸 자리에 디렉터리에서 사람을 고르는 칸이 선다(people). 빈 줄의 기본 role(defaultRoles)과 아래
 *   안내(hint)도 그 카드의 것을 받는다.
 * - data-testid: `<testId>-fields`, `<testId>-<action>-tenants|tenants-all|tenants-fixed|role|groups|people`, `<testId>-toggle`.
 */

/** 한 줄의 주체. 허브 정책은 tenants 를, 여섯 종류의 기록은 people(sub)을 갖는다. */
export interface PolicySubjects {
  roles: string[];
  groups: string[];
  tenants?: string[];
  people?: string[];
}

/** 사람 칸의 재료. directory 는 고를 수 있는 멤버이고 known 은 응답이 실은 이름(나간 사람 포함)이다. */
export interface PeopleOptions {
  directory: readonly TenantPerson[];
  known: readonly PersonRef[];
}

export interface AccessPolicyEditorProps<V extends Record<keyof V, PolicySubjects> = HubAccess> {
  value: V;
  onChange: (next: V) => void;
  /** 그리는 줄과 순서. 기본은 허브 항목의 세 동작이다. */
  actions?: readonly (keyof V & string)[];
  /** platform-admin 이면 참. 테넌트 칸이 없으면 쓰지 않는다. */
  canShare?: boolean;
  /** 다른 테넌트에 열 수 있는 kind(remote·entry·image)면 참. 기본 참. */
  crossTenant?: boolean;
  /** 다른 테넌트를 넣을 수 있는 동작. 기본은 셋 다다. */
  tenantActions?: readonly string[];
  /** 거짓이면 테넌트 칸과 그 안내를 그리지 않는다. 여섯 종류의 기록은 테넌트 안의 것이다. 기본 참. */
  tenants?: boolean;
  /** 주면 줄마다 디렉터리에서 사람을 고르는 칸이 선다. */
  people?: PeopleOptions;
  /** 동작마다의 뜻. 기본은 허브 항목의 것이다. hint 가 비면 그리지 않는다. */
  labels?: Record<keyof V & string, { title: string; hint: string }>;
  /** 줄을 비웠을 때의 최소 role. 기본은 허브 항목의 것이다. */
  defaultRoles?: Partial<Record<keyof V & string, string>>;
  /** 아래 안내. 기본은 허브 정책의 기본 role 문장이다. */
  hint?: ReactNode;
  /** 경계를 넓히는 저장에 드는 scope. 안내 문장에 쓴다. */
  shareScope?: string;
  /** 항목을 가진 테넌트를 부르는 말. 허브 항목은 "게시한 테넌트", Skill 은 "소유 테넌트" 다. */
  ownerLabel?: string;
  /** 접었다 펼 수 있는 섹션으로 그린다. 게시 다이얼로그와 등록 폼은 접힘으로 시작한다. */
  collapsible?: boolean;
  defaultOpen?: boolean;
  disabled?: boolean;
  testId?: string;
}

export function AccessPolicyEditor<V extends Record<keyof V, PolicySubjects> = HubAccess>({
  value,
  onChange,
  actions = HUB_ACTIONS as unknown as readonly (keyof V & string)[],
  canShare = false,
  crossTenant = true,
  tenantActions = HUB_ACTIONS,
  tenants = true,
  people,
  labels: labelsProp,
  defaultRoles = DEFAULT_MIN_ROLE as Partial<Record<keyof V & string, string>>,
  hint,
  shareScope = "hub:share",
  ownerLabel: ownerProp,
  collapsible = false,
  defaultOpen = !collapsible,
  disabled = false,
  testId = "access",
}: AccessPolicyEditorProps<V>) {
  const t = useT();
  const text = t.shared.accessPolicyEditor;
  const labels = labelsProp ?? (t.hub.access.actions as Record<keyof V & string, { title: string; hint: string }>);
  const ownerLabel = ownerProp ?? t.hub.access.owner;
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = `${useId()}-body`;

  function update(action: keyof V & string, patch: Partial<PolicySubjects>) {
    onChange({ ...value, [action]: { ...value[action], ...patch } });
  }

  const tenantsLocked = disabled || !crossTenant;
  const tenantsAddLocked = tenantsLocked || !canShare;
  const groupsOffered = useAuthState().mode !== "local";
  const storedGroups = actions.some((action) => value[action].groups.length > 0);
  // 첫 칸은 테넌트나 사람이다. 둘 다 없으면 role 과 그룹만 선다
  const firstColumn = tenants || Boolean(people);

  const body = (
    <div id={bodyId} className="flex flex-col gap-3" data-testid={`${testId}-fields`}>
      {actions.map((action) => {
        const s: PolicySubjects = value[action];
        const stored = s.tenants ?? [];
        const all = stored.includes("*");
        const chips = stored.filter((tenant) => tenant !== "*");
        const showGroups = groupsOffered || s.groups.length > 0;
        const columns = [firstColumn ? "1fr" : null, "10rem", showGroups ? "1fr" : null].filter(Boolean).length;
        return (
          <div key={action} className="rounded-card border border-line bg-surface px-3 py-2.5" data-testid={`${testId}-${action}`}>
            <div className="mb-2 flex items-center gap-2">
              <Badge variant={action === "manage" ? "accent" : action === "consume" || action === "use" ? "info" : "default"}>{labels[action].title}</Badge>
              {labels[action].hint ? <span className="text-xs text-muted">{labels[action].hint}</span> : null}
            </div>
            <div className={cn("grid gap-3", columns === 3 ? "sm:grid-cols-[1fr_10rem_1fr]" : columns === 2 ? (firstColumn ? "sm:grid-cols-[1fr_10rem]" : "sm:grid-cols-[10rem_1fr]") : "sm:grid-cols-[10rem]")}>
              {people ? (
                <div className="flex flex-col gap-1">
                  <Label htmlFor={`${testId}-${action}-people`}>{t.detail.ownerAccessCard.people}</Label>
                  <PeopleInput
                    id={`${testId}-${action}-people`}
                    testId={`${testId}-${action}-people`}
                    values={s.people ?? []}
                    onChange={(next) => update(action, { people: next })}
                    options={people}
                    disabled={disabled}
                  />
                </div>
              ) : !tenants ? null : tenantActions.includes(action) ? (
                <div className="flex flex-col gap-1">
                  <Label htmlFor={`${testId}-${action}-tenants`}>{text.tenants}</Label>
                  <ChipInput
                    id={`${testId}-${action}-tenants`}
                    testId={`${testId}-${action}-tenants`}
                    values={chips}
                    onChange={(next) => update(action, { tenants: all ? ["*", ...next] : next })}
                    canAdd={!tenantsAddLocked}
                    canRemove={!tenantsLocked}
                    placeholder={all ? text.allTenants : text.ownerOnly(ownerLabel)}
                  />
                  <label className={cn("flex items-center gap-1.5 text-xs", tenantsAddLocked && !all ? "text-dim" : "text-muted")}>
                    <input
                      type="checkbox"
                      data-testid={`${testId}-${action}-tenants-all`}
                      checked={all}
                      // 넓히기(체크)는 shareScope(hub:share·skill:share), 좁히기(해제)는 manage 만으로 된다
                      disabled={all ? tenantsLocked : tenantsAddLocked}
                      onChange={(e) => update(action, { tenants: e.target.checked ? ["*", ...chips] : chips })}
                    />
                    {text.allTenantsCheck}
                  </label>
                </div>
              ) : (
                <p className="self-center text-xs text-muted" data-testid={`${testId}-${action}-tenants-fixed`}>
                  {text.ownerFixed(ownerLabel)}
                </p>
              )}
              <div className="flex flex-col gap-1">
                <Label htmlFor={`${testId}-${action}-role`}>{text.minRole}</Label>
                <Select
                  id={`${testId}-${action}-role`}
                  data-testid={`${testId}-${action}-role`}
                  value={s.roles[0] ?? ""}
                  disabled={disabled}
                  onChange={(e) => update(action, { roles: e.target.value ? [e.target.value] : [] })}
                >
                  <option value="">{text.defaultRole(defaultRoles[action] ?? DEFAULT_MIN_ROLE.manage)}</option>
                  {ACCESS_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </Select>
              </div>
              {showGroups ? (
                <div className="flex flex-col gap-1">
                  <Label htmlFor={`${testId}-${action}-groups`}>{text.oktaGroups}</Label>
                  <ChipInput
                    id={`${testId}-${action}-groups`}
                    testId={`${testId}-${action}-groups`}
                    values={s.groups}
                    onChange={(next) => update(action, { groups: next })}
                    canAdd={!disabled && groupsOffered}
                    canRemove={!disabled}
                    placeholder={text.groupPlaceholder}
                  />
                </div>
              ) : null}
            </div>
          </div>
        );
      })}
      <p className="text-xs text-muted" data-testid={`${testId}-hint`}>
        {hint ?? [text.hint, ...(groupsOffered ? [text.hintEither] : [])].join(" ")}
      </p>
      {!groupsOffered && storedGroups ? (
        <p className="text-xs text-warn-fg" data-testid={`${testId}-groups-unused`}>
          {text.groupsUnused}
        </p>
      ) : null}
      {!tenants ? null : !crossTenant ? (
        <p className="text-xs text-muted" data-testid={`${testId}-cross-tenant-reason`}>
          {text.crossTenant(ownerLabel)}
        </p>
      ) : !canShare ? (
        <p className="text-xs text-warn-fg" data-testid={`${testId}-share-reason`}>
          {text.share(shareScope)}
        </p>
      ) : null}
    </div>
  );

  if (!collapsible) return body;
  return (
    <div className="flex flex-col gap-2">
      <button
        type="button"
        data-testid={`${testId}-toggle`}
        aria-expanded={open}
        aria-controls={bodyId}
        className="flex items-center gap-2 rounded-item py-1 text-left text-sm font-medium text-fg hover:text-heading focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-ring"
        onClick={() => setOpen((v) => !v)}
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={cn("size-4 text-label transition-transform", open && "rotate-90")}>
          <path d="M6 4l4 4-4 4" />
        </svg>
        <span>{t.shared.accessPolicyCard.title}</span>
        <span className="text-xs font-normal text-muted">{open ? "" : text.collapsed}</span>
      </button>
      {open ? body : null}
    </div>
  );
}

/**
 * 칩 입력. Enter·쉼표·blur 로 값을 더하고 칩의 × 로 뺀다. canAdd 가 거짓이면 입력만 막고 칩은 그대로 뺄 수 있다.
 * data-testid: 입력은 `<testId>`, 칩은 `<testId>-chip-<값>`, 제거 버튼은 `<testId>-remove-<값>`.
 */
export function ChipInput({
  id,
  testId,
  values,
  onChange,
  canAdd = true,
  canRemove = true,
  placeholder,
}: {
  id?: string;
  testId: string;
  values: string[];
  onChange: (next: string[]) => void;
  canAdd?: boolean;
  canRemove?: boolean;
  placeholder?: string;
}) {
  const [text, setText] = useState("");

  function commit() {
    const items = text
      .split(",")
      .map((item) => item.trim())
      .filter((item) => item && !values.includes(item));
    if (items.length) onChange([...values, ...items]);
    setText("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      commit();
    } else if (e.key === "Backspace" && !text && values.length && canRemove) {
      onChange(values.slice(0, -1));
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <Chips testId={testId} values={values} onRemove={canRemove ? (v) => onChange(values.filter((x) => x !== v)) : undefined} />
      <Input
        id={id}
        data-testid={testId}
        className="h-8 text-xs"
        value={text}
        disabled={!canAdd}
        placeholder={canAdd ? placeholder : undefined}
        autoComplete="off"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        onBlur={commit}
      />
    </div>
  );
}

/**
 * 칩 목록. ChipInput 과 PeopleInput 이 같이 쓴다. label 을 주면 값 대신 그 글을 보인다(사람 칸은 sub 대신 이름). onRemove 가 없으면
 * × 가 서지 않는다. data-testid: 목록은 `<testId>-chips`, 칩은 `<testId>-chip-<값>`, 제거 버튼은 `<testId>-remove-<값>`.
 */
function Chips({ testId, values, label, onRemove }: { testId: string; values: readonly string[]; label?: (value: string) => string; onRemove?: (value: string) => void }) {
  if (!values.length) return null;
  return (
    <ul className="flex flex-wrap gap-1" data-testid={`${testId}-chips`}>
      {values.map((v) => {
        const shown = label ? label(v) : v;
        return (
          <li key={v}>
            <Badge variant="muted" className={label ? undefined : "font-mono"} data-testid={`${testId}-chip-${v}`}>
              {shown}
              {onRemove ? (
                <button
                  type="button"
                  aria-label={`Remove ${shown}`}
                  data-testid={`${testId}-remove-${v}`}
                  className="ml-0.5 rounded-full text-muted hover:text-err-fg"
                  onClick={() => onRemove(v)}
                >
                  ×
                </button>
              ) : null}
            </Badge>
          </li>
        );
      })}
    </ul>
  );
}

/** 한 번에 보이는 후보의 수. 더 좁히려면 이름을 더 적는다. */
const PEOPLE_MATCHES = 8;

/**
 * 사람 칸 (P91 5.4절). 값은 sub 이고 칩에는 이름을 보인다. 이름(또는 sub)의 일부를 적으면 아래에 맞는 멤버가 서고, 누르거나 Enter 로
 * 첫 후보를 더한다. 디렉터리에 없는 sub 는 손으로 넣지 못한다(서버가 422 unknown_person 으로 거절한다). 테넌트를 나간 사람은 칩에
 * "(테넌트에서 나감)" 이 붙고 뺄 수만 있다.
 * data-testid: 입력은 `<testId>`, 후보는 `<testId>-option-<sub>`, 칩과 제거 버튼은 Chips 와 같다.
 */
function PeopleInput({
  id,
  testId,
  values,
  onChange,
  options,
  disabled,
}: {
  id: string;
  testId: string;
  values: string[];
  onChange: (next: string[]) => void;
  options: PeopleOptions;
  disabled: boolean;
}) {
  const t = useT();
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const matches = q
    ? options.directory.filter((p) => !values.includes(p.sub) && (p.name.toLowerCase().includes(q) || p.sub.toLowerCase().includes(q))).slice(0, PEOPLE_MATCHES)
    : [];

  function add(sub: string) {
    onChange([...values, sub]);
    setQuery("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
      if (matches[0]) add(matches[0].sub);
    } else if (e.key === "Escape" && query) {
      e.stopPropagation();
      setQuery("");
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <Chips testId={testId} values={values} label={(sub) => personLabel(t, sub, options)} onRemove={disabled ? undefined : (sub) => onChange(values.filter((x) => x !== sub))} />
      <Input
        id={id}
        data-testid={testId}
        className="h-8 text-xs"
        value={query}
        disabled={disabled}
        placeholder={t.detail.ownerAccessCard.peoplePlaceholder}
        autoComplete="off"
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={onKeyDown}
      />
      {matches.length ? (
        <ul className="flex flex-col rounded-chip border border-line bg-surface py-0.5 shadow-popover" data-testid={`${testId}-options`}>
          {matches.map((p) => (
            <li key={p.sub}>
              <button
                type="button"
                data-testid={`${testId}-option-${p.sub}`}
                className="flex h-7 w-full items-center justify-between gap-2 px-2 text-left text-xs text-fg hover:bg-hover hover:text-heading focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-ring"
                onClick={() => add(p.sub)}
              >
                <span className="truncate">{p.name}</span>
                <span className="shrink-0 font-mono text-[11px] text-muted">{p.role}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
