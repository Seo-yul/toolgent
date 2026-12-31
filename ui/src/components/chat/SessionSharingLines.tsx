/**
 * 대화한 사람에게 보이는 공유와 열람의 줄 (P90). 열린 공유는 끝나는 때와 "공유 끝내기" 단추, 그 공유로 읽은 사람을 적고, 사유를
 * 입력하고 이 대화를 연 사람은 한 건에 한 줄씩 연 사람과 때, 사유를 적는다. 채팅과 세션 탭의 상세가 같이 쓴다. 적을 것이 없으면
 * 아무것도 그리지 않는다.
 *
 * data-testid: 묶음 `{testId}`, 공유 줄 `{testId}-shared`, 끝내기 `{testId}-stop`, 읽은 사람 `{testId}-readers`, 열람
 * `{testId}-inspection-{i}`, 끝내기 실패 `{testId}-error`.
 *
 * 공유를 여는 확인 창(`ShareDialog`)도 여기에 있다. 세션 메뉴와 세션 탭의 상세가 같은 문장으로 묻는다.
 */
import { useMutation } from "@tanstack/react-query";

import { ErrorMessage, describeError } from "@/components/ErrorMessage";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useT } from "@/i18n";
import { cn, formatDate } from "@/lib/utils";

import { shareOpen, useSessionSharing, useShareActions, type SessionSharing } from "./useSessionSharing";

export function SessionSharingLines({ sharing, onStop, className, testId = "session-sharing" }: { sharing: SessionSharing | undefined; onStop?: () => Promise<void>; className?: string; testId?: string }) {
  const t = useT();
  const text = t.chat.sharing;
  const stop = useMutation({ mutationFn: async () => onStop?.() });
  if (!sharing) return null;
  const open = shareOpen(sharing) ? sharing.share : null;
  const readers = open?.read_by ?? [];
  if (!open && !sharing.inspections.length) return null;
  return (
    <div className={cn("flex flex-col gap-1 text-xs text-muted", className)} data-testid={testId}>
      {open ? (
        <span className="flex flex-wrap items-center gap-2">
          <span data-testid={`${testId}-shared`}>{text.sharedUntil(formatDate(t, open.expires_at))}</span>
          {onStop ? (
            <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" disabled={stop.isPending} data-testid={`${testId}-stop`} onClick={() => stop.mutate()}>
              {stop.isPending ? text.stopping : text.stop}
            </Button>
          ) : null}
        </span>
      ) : null}
      {readers.length ? <span data-testid={`${testId}-readers`}>{text.readBy(readers.map((r) => r.name || r.sub).join(", "))}</span> : null}
      {sharing.inspections.map((g, i) => (
        <span key={`${g.reader_sub}-${g.opened_at}`} data-testid={`${testId}-inspection-${i}`}>
          {text.inspected(g.reader_name || g.reader_sub, formatDate(t, g.opened_at), g.reason)}
        </span>
      ))}
      <ErrorMessage error={stop.error} testId={`${testId}-error`} />
    </div>
  );
}

/** 채팅의 공유 줄이다. 대화를 되살릴 때 읽은 상세와 공유를 열고 끝낸 답으로 채운 캐시를 그리고 그 자리에서 공유를 끝낸다. */
export function ChatSharing({ agentId, sessionId }: { agentId: string; sessionId: string }) {
  const sharing = useSessionSharing(agentId, sessionId);
  const actions = useShareActions(agentId);
  return <SessionSharingLines sharing={sharing} onStop={actions ? () => actions.stop(sessionId) : undefined} className="px-5 pt-3" testId="chat-sharing" />;
}

/** 공유를 열기 전에 묻는 창이다. dialog 는 useConfirmAction 의 것을 펼친다. 서버가 거절하면 창 안에 까닭을 보인다. */
export function ShareDialog({ dialog, error }: { dialog: { open: boolean; pending: boolean; onConfirm: () => void; onCancel: () => void }; error: unknown }) {
  const t = useT();
  const text = t.chat.sharing;
  return <ConfirmDialog {...dialog} title={text.share} description={text.dialog} confirmLabel={text.share} confirmVariant="default" pendingLabel={text.sharing} error={error ? describeError(t, error).text : null} />;
}
