import ControlButton from "../../../components/ControlButton";
import { M } from "../../../components/Shell";
import { againstBooked, clockText, firstName, minutesText, secondsOf, useHandOver, useSince, type OnLine } from "./clock";
import { hoursText } from "./line";

const icon = (n: string, c = "text-ink-tertiary") => <M n={n} c={`text-base ${c}`} />;

/** The clock on one line of work: start, pause and finish it here, with all the line's time against
 *  what was booked. Someone who can't clock in only reads who is on it and for how long. */
export default function LineClock({ name, people, at, booked, me, canClock, busy, onStart, onPause, onStop }: {
  name: string; /** Everyone with time on this line. */ people: OnLine[]; /** When `people` was loaded. */ at: number;
  booked: number; me?: string; canClock: boolean; busy?: boolean;
  onStart: () => Promise<void>; onPause: (entryIds: string[]) => Promise<void>; onStop: (entryIds: string[]) => Promise<void>;
}) {
  const on = people.filter((p) => p.running);
  const mine = people.find((p) => p.employee_id === me);
  const state = mine?.running ? "on" : mine?.paused ? "paused" : "off";
  const sec = secondsOf(people, useSince(on.length > 0, at));
  const { box, acted } = useHandOver(state);
  const press = (fn: () => Promise<void>) => () => { acted(); void fn(); };

  const live = on.length > 0, paused = !live && state === "paused";
  const others = on.filter((p) => p.employee_id !== me).map((p) => firstName(p.name)).join(", ");
  const vs = booked > 0 ? againstBooked(sec, booked) : null;
  const over = !!vs?.over;
  const shown = live || paused;
  if (!canClock && !shown && sec < 60) return null;
  const button = "max-sm:h-11 max-sm:flex-1";
  const ink = over ? "text-amber-800" : live ? "text-emerald-700" : "text-ink-primary";

  return (
    <div ref={box} role="group" aria-label={`Clock for ${name}`} className="col-span-full mt-2 flex flex-wrap items-center gap-x-[15px] gap-y-3">
      {canClock && (
        <div className="flex gap-2 max-sm:order-last max-sm:w-full">
          {state === "on" ? <>
            <ControlButton className={button} disabled={busy} icon={icon("pause")} aria-label={`Pause ${name}`} onClick={press(() => onPause(mine!.entry_ids))}>Pause</ControlButton>
            <ControlButton className={button} disabled={busy} icon={icon("stop")} aria-label={`Clock out of ${name}`} onClick={press(() => onStop(mine!.entry_ids))}>Clock out</ControlButton>
          </> : state === "paused"
            ? <ControlButton variant="main" className={button} disabled={busy} icon={icon("play_arrow", "")} aria-label={`Resume ${name}`} onClick={press(onStart)}>Resume</ControlButton>
            : <ControlButton className={button} disabled={busy} icon={icon("play_arrow")} aria-label={`Clock in to ${name}`} onClick={press(onStart)}>Clock in</ControlButton>}
        </div>
      )}
      {shown ? (
        <div className="w-[230px] max-sm:w-full">
          <div className="flex items-baseline gap-2">
            {live && <span aria-hidden="true" className={`h-[7px] w-[7px] shrink-0 self-center rounded-full ${over ? "bg-amber-600" : "bg-emerald-600"}`} />}
            <span className={`text-sm font-semibold tabular-nums ${ink}`}>{live ? clockText(sec) : minutesText(sec)}</span>
            {others && <span className="min-w-0 truncate text-label text-ink-secondary" title={on.map((p) => p.name).join(", ")}>{state === "on" ? `with ${others}` : others}</span>}
            {vs && <span className={`ml-auto shrink-0 text-label tabular-nums ${over ? "text-amber-800" : "text-ink-tertiary"}`}>{vs.text}</span>}
          </div>
          {vs && (
            <div role="progressbar" aria-label={`Time used on ${name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.floor(sec / (booked * 36)))}
              aria-valuetext={`${minutesText(sec)} of ${hoursText(booked)}`} className="mt-1.5 h-[3px] overflow-hidden rounded-full bg-slate-200">
              <div className={`h-full rounded-full ${over ? "bg-amber-500" : live ? "bg-emerald-600" : "bg-slate-400"}`} style={{ width: `${Math.min(100, sec / (booked * 36))}%` }} />
            </div>
          )}
        </div>
      ) : sec >= 60 && (
        <span className="flex flex-wrap gap-x-3.5 text-label tabular-nums text-ink-secondary">
          <span>Worked {minutesText(sec)}{booked > 0 ? ` of ${hoursText(booked)}` : ""}</span>
          {over && <span className="text-amber-800">{vs!.text}</span>}
        </span>
      )}
    </div>
  );
}
