import { useEffect, useId, useRef, type ReactNode } from "react";
import ControlButton from "../../components/ControlButton";
import { M } from "../../components/Shell";
import { newDraft, useDraft, type Draft } from "../../lib/draft";

// What to know before working on this job, pinned at the top of its Activity: the item was here
// a few days ago, and the notes kept on the customer and on the item ("Prefers a text, not a call.").

export type Comeback = { is_comeback?: boolean; count?: number; days_since?: number | null; prior_order_id?: string | null; prior_order_number?: string };
type Noted = { id?: string; watch_out?: string | null } | null | undefined;
type Editing = { open: boolean; /** Just opened: it takes the focus once, not when a tab brings it back. */ fresh: boolean; busy: boolean; /** What was typed. null: left as it is saved. */ asset: string | null; customer: string | null };
/** Kept by the job, so folding the panel or changing tab never loses the words. */
export type KnowDraft = Draft<Editing>;
export const newKnowDraft = (): KnowDraft => newDraft<Editing>({ open: false, fresh: false, busy: false, asset: null, customer: null });
export const closeKnow = (draft: KnowDraft) => draft.set({ open: false, asset: null, customer: null });

export const knowCount = (comeback: Comeback | null, asset: Noted, customer: Noted) =>
  [comeback?.is_comeback, asset?.watch_out, customer?.watch_out].filter(Boolean).length;
export const knowText = (n: number) => `${n} to know`;

function backAfter(days?: number | null) {
  if (days == null) return "Back again.";
  return days === 0 ? "Back the same day." : `Back after ${days} ${days === 1 ? "day" : "days"}.`;
}

/** "2 to know" beside the job's tags, where the Activity is behind a tab that may be scrolled out of sight. */
export function KnowMark({ text, onOpen }: { text: string; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} aria-label={`${text} about this job. Open activity`}
      className="hit44 inline-flex h-6 items-center whitespace-nowrap rounded text-label font-medium text-amber-800 hover:underline">{text}</button>
  );
}

const LINK = "hit44 rounded font-medium text-primary hover:underline";
function Pinned({ icon, about, action, children }: { icon: string; about?: string; action?: ReactNode; children: ReactNode }) {
  return (
    <li className="grid grid-cols-[54px_minmax(0,1fr)] gap-x-3.5 border-b border-hairline py-3 first:pt-0">
      <span aria-hidden="true" className="flex h-[22px] items-center justify-end text-amber-700"><M n={icon} c="text-base" /></span>
      <div className="flex min-w-0 items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="whitespace-pre-line break-words text-md text-ink-primary">{children}</p>
          {about && <p className="mt-0.5 text-label text-ink-tertiary">{about}</p>}
        </div>
        {action}
      </div>
    </li>
  );
}

export default function KnowNotes({ comeback, asset, customer, draft, readOnly, touch, onEdit, onSave, onOpenJob }: {
  comeback: Comeback | null; asset: Noted; customer: Noted; draft: KnowDraft; readOnly?: boolean; touch?: boolean;
  onEdit: () => void; onSave: () => Promise<unknown>; /** Left out where the earlier job may not be opened. */ onOpenJob?: () => void;
}) {
  const { open, busy, asset: typedAsset, customer: typedCustomer } = useDraft(draft);
  const box = useRef<HTMLElement>(null);
  const editing = open && !readOnly;
  const was = useRef(editing);
  useEffect(() => {
    if (editing && draft.get().fresh) { draft.set({ fresh: false }); box.current?.querySelector("textarea")?.focus(); }
    if (was.current && !editing) box.current?.querySelector<HTMLElement>("[data-edit]")?.focus();
    was.current = editing;
  }, [editing, draft]);
  const both = !!asset?.watch_out && !!customer?.watch_out;
  const id = useId();
  if (!editing && !knowCount(comeback, asset, customer)) return null;
  const edit = (whose: string) => !readOnly && (
    <button type="button" data-edit onClick={onEdit} aria-label={`Edit the note about ${whose}`} className="hit44 shrink-0 rounded text-label font-medium leading-[22px] text-ink-secondary hover:text-ink-primary">Edit</button>
  );
  const field = (key: "customer" | "asset", label: string, saved?: string | null, typed?: string | null) => (
    <div>
      <label htmlFor={`${id}-${key}`} className="mb-1.5 block text-label text-ink-secondary">{label}</label>
      <textarea id={`${id}-${key}`} rows={2} value={typed ?? saved ?? ""} disabled={busy} onChange={(e) => draft.set({ [key]: e.target.value })}
        className="block w-full resize-none rounded-md border-0 bg-white px-3 py-2 text-md text-ink-primary shadow-control outline-none focus:ring-2 focus:ring-primary" />
    </div>
  );
  return (
    <section ref={box} aria-label="To know about this job" className="pb-6">
      <ul className="flex flex-col">
        {comeback?.is_comeback && (
          <Pinned icon="replay" about={(comeback.count ?? 0) > 1 ? `${comeback.count} visits in 45 days` : undefined}>
            {backAfter(comeback.days_since)} Check the earlier fix first.{comeback.prior_order_number && <>{" "}{onOpenJob
              ? <button type="button" onClick={onOpenJob} aria-label={`Open ${comeback.prior_order_number}, the earlier job`} className={`${LINK} whitespace-nowrap`}>{comeback.prior_order_number}</button>
              : <span className="whitespace-nowrap text-ink-secondary">{comeback.prior_order_number}</span>}</>}
          </Pinned>
        )}
        {!editing && customer?.watch_out && <Pinned icon="warning" about={both ? "About the customer" : undefined} action={edit("the customer")}>{customer.watch_out}</Pinned>}
        {!editing && asset?.watch_out && <Pinned icon="warning" about={both ? "About this asset" : undefined} action={edit("this asset")}>{asset.watch_out}</Pinned>}
      </ul>
      {editing && (
        <form aria-label="Notes to know" className="flex flex-col gap-3 border-b border-hairline py-4"
          onSubmit={(e) => { e.preventDefault(); void onSave(); }}
          onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); if (typedAsset === null && typedCustomer === null) closeKnow(draft); } }}>
          {customer?.id && field("customer", "About the customer", customer.watch_out, typedCustomer)}
          {asset?.id && field("asset", "About this asset", asset.watch_out, typedAsset)}
          <div className="flex gap-2.5">
            <ControlButton type="submit" variant="main" touch={touch} busy={busy}>Save</ControlButton>
            <ControlButton touch={touch} disabled={busy} onClick={() => closeKnow(draft)}>Cancel</ControlButton>
          </div>
        </form>
      )}
    </section>
  );
}
