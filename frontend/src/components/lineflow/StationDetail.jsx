import { useEffect } from "react";
import { AlertTriangle, ArrowRight, Info, Lightbulb, OctagonAlert, X } from "lucide-react";

import HourlyBars from "./HourlyBars";
import { LEVEL_INK, fmt, machineLabel, riskOf, stationTitle, statusOf } from "./flowTheme";

const LEVEL_ICON = { critical: OctagonAlert, warn: AlertTriangle, info: Info };

export function ReasonList({ reasons, empty }) {
  if (!reasons?.length) return empty ? <p className="text-sm text-slate-500">{empty}</p> : null;
  return (
    <ul className="space-y-1.5">
      {reasons.map((r, i) => {
        const Icon = LEVEL_ICON[r.level] || Info;
        return (
          <li key={`${r.code}-${i}`} className="flex gap-2 text-sm leading-snug text-slate-800">
            <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${LEVEL_INK[r.level] || LEVEL_INK.info}`} aria-hidden />
            <span>{r.text}</span>
          </li>
        );
      })}
    </ul>
  );
}

export function StatusChip({ station, className = "" }) {
  const st = statusOf(station);
  const Icon = st.icon;
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${st.chip} ${className}`}>
      <Icon className={`h-3.5 w-3.5 ${st.ink}`} aria-hidden />
      {st.label}
    </span>
  );
}

export function RiskChip({ station, className = "" }) {
  const rk = riskOf(station);
  const Icon = rk.icon;
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${rk.chip} ${className}`}>
      <Icon className={`h-3.5 w-3.5 ${rk.ink}`} aria-hidden />
      {rk.label}
    </span>
  );
}

function Fact({ label, value, hint }) {
  return (
    <div className="rounded-lg bg-slate-50 px-3 py-2">
      <div className="text-[11px] uppercase tracking-wide text-slate-500">{label}</div>
      <div className="text-base font-semibold text-slate-900 tabular-nums">{value}</div>
      {hint ? <div className="text-[11px] text-slate-500">{hint}</div> : null}
    </div>
  );
}

function FlowChip({ item, byNo, onSelect, waiting, feeder }) {
  const s = byNo[item.machine_no];
  const st = statusOf(s);
  const Icon = st.icon;
  return (
    <button
      type="button"
      onClick={() => onSelect(item.machine_no)}
      className={`flex w-full items-center gap-1.5 rounded-lg border px-2 py-1.5 text-left text-xs ${st.tile} hover:brightness-95`}
    >
      <Icon className={`h-3.5 w-3.5 shrink-0 ${st.ink}`} aria-hidden />
      <span className="min-w-0 flex-1">
        <span className="block font-semibold text-slate-900">{machineLabel(item.machine_no)}</span>
        <span className="block leading-tight text-slate-600">
          {Math.round((item.share || 0) * 100)}% {feeder ? "comes here" : "goes there"}
          {waiting ? ` · ${waiting} bundles WIP` : ""}
        </span>
      </span>
    </button>
  );
}

/** Everything known about one station — a side panel on wide screens, a
 *  bottom sheet on phones. */
export default function StationDetail({ station: s, data, byNo, onSelect, onClose }) {
  useEffect(() => {
    if (!s) return undefined;
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [s, onClose]);

  if (!s) return null;
  const f = s.forecast || {};
  const title = stationTitle(s);
  const hours = (data?.hours ?? []).map((h) => ({
    label: h.label,
    actual: s.hourly?.[h.hour] ?? 0,
    target: h.is_break || !h.target ? 0 : s.need || 0,
    is_break: h.is_break,
    is_current: h.is_current,
    is_future: h.is_future,
  }));
  const waitingFrom = Object.fromEntries((s.wip?.from ?? []).map((q) => [q.machine_no, q.bundles]));

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label={`Station ${machineLabel(s.machine_no)}`}>
      <button type="button" className="absolute inset-0 bg-slate-900/40 md:bg-slate-900/20" onClick={onClose} aria-label="Close" />
      <aside className="absolute inset-x-0 bottom-0 max-h-[88vh] overflow-y-auto rounded-t-2xl bg-white shadow-2xl md:inset-y-0 md:left-auto md:right-0 md:max-h-none md:w-[440px] md:rounded-none">
        <div className="sticky top-0 z-10 flex items-start gap-3 border-b border-slate-200 bg-white px-4 py-3">
          {s.operator?.photo_url ? (
            <img
              src={s.operator.photo_url}
              alt=""
              className="h-12 w-12 shrink-0 rounded-full border border-slate-200 object-cover"
              onError={(e) => {
                e.currentTarget.style.display = "none";
              }}
            />
          ) : null}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold text-slate-900">{machineLabel(s.machine_no)}</h2>
              <StatusChip station={s} />
              {s.is_bottleneck ? (
                <span className="rounded-full bg-red-600 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-white">
                  Bottleneck
                </span>
              ) : null}
            </div>
            {title ? <p className="truncate text-sm text-slate-700">{title}</p> : null}
            <p className="truncate text-xs text-slate-500">
              {s.operator
                ? `${s.operator.name}${s.operator.designation ? ` · ${s.operator.designation}` : ""}${
                    s.logged_in ? ` · in since ${s.login_at}` : " · not punched in now"
                  }`
                : "No operator punched in today"}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
            aria-label="Close station details"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-5 px-4 py-4 pb-10">
          {s.action ? (
            <div className="flex gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3 py-2.5 text-sm text-slate-900">
              <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" aria-hidden />
              <span>
                <span className="font-semibold">What to do: </span>
                {s.action}
              </span>
            </div>
          ) : null}

          <div className="grid grid-cols-3 gap-2">
            <Fact
              label="Pace now"
              value={`${fmt(s.rate_now)}/hr`}
              hint={s.need ? `${s.need_basis === "target" ? "needs" : "own pace"} ${s.need}/hr` : `last ${s.look_min} min`}
            />
            <Fact label="Hour before" value={s.rate_prev == null ? "—" : `${s.rate_prev}/hr`} hint="the stretch before" />
            <Fact label="Today" value={`${s.pieces} pcs`} hint={`${s.bundles} bundles`} />
            <Fact
              label="WIP"
              value={s.wip?.bundles ? `${s.wip.bundles} bdl` : "0"}
              hint={s.wip?.bundles ? `${s.wip.pieces} pcs in front` : "bundles in front"}
            />
            <Fact
              label="Last bundle"
              value={s.last_scan_at || "—"}
              hint={s.cycle_min ? `usually every ${Math.round(s.cycle_min)} min` : s.idle_min != null ? `${s.idle_min} min ago` : ""}
            />
            <Fact
              label="NPT today"
              value={`${s.npt_minutes || 0} min`}
              hint={`${s.defects || 0} defect${s.defects === 1 ? "" : "s"} at QC`}
            />
          </div>

          <section>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Why — right now</h3>
            <ReasonList reasons={s.reasons} empty="Nothing is holding this station back right now." />
          </section>

          <section>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-900">Next hour</h3>
              <RiskChip station={s} />
              {f.is_new ? (
                <span className="rounded-full bg-slate-900 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-white">
                  New
                </span>
              ) : null}
            </div>
            {s.status === "off" || s.status === "unmeasured" ? (
              <p className="text-sm text-slate-500">No forecast — this station is not scanning bundles.</p>
            ) : (
              <>
                <p className="mb-2 text-sm text-slate-700 tabular-nums">
                  Expected ≈{fmt(f.rate)} pcs/hr
                  {f.inflow != null ? <> · receives ≈{f.inflow}/hr</> : null}
                  {f.inflow != null ? <> · queue after ≈{fmt(f.queue_pieces)} pcs</> : null}
                </p>
                <ReasonList reasons={f.reasons} empty="No trouble expected if work continues like this." />
              </>
            )}
          </section>

          {s.feeders?.length || s.nexts?.length ? (
            <section>
              <h3 className="mb-2 text-sm font-semibold text-slate-900">Work flow through this station</h3>
              <div className="grid grid-cols-[minmax(0,1fr)_auto_auto_auto_minmax(0,1fr)] items-center gap-2">
                <div className="space-y-1.5">
                  {s.feeders?.length ? (
                    s.feeders.map((x) => (
                      <FlowChip key={x.machine_no} item={x} byNo={byNo} onSelect={onSelect} waiting={waitingFrom[x.machine_no]} feeder />
                    ))
                  ) : (
                    <p className="text-xs text-slate-500">Fed from cutting / an unscanned table</p>
                  )}
                </div>
                <ArrowRight className="h-4 w-4 text-slate-400" aria-hidden />
                <div className="rounded-lg border-2 border-slate-900 px-2 py-1.5 text-center text-xs font-semibold text-slate-900">
                  {machineLabel(s.machine_no)}
                </div>
                <ArrowRight className="h-4 w-4 text-slate-400" aria-hidden />
                <div className="space-y-1.5">
                  {s.nexts?.length ? (
                    s.nexts.map((x) => <FlowChip key={x.machine_no} item={x} byNo={byNo} onSelect={onSelect} />)
                  ) : (
                    <p className="text-xs text-slate-500">Last scanned station</p>
                  )}
                </div>
              </div>
              <p className="mt-2 text-[11px] text-slate-500">
                Learned from where each bundle was scanned next. WIP = bundles the feeder has passed today that this station
                has not passed yet.
              </p>
            </section>
          ) : null}

          <section>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Pieces per hour today</h3>
            <HourlyBars
              hours={hours}
              compact
              height={110}
              targetName={s.need_basis === "target" ? "Needed" : "Own pace"}
            />
          </section>

          {s.slot ? (
            <section className="rounded-xl border border-slate-200 px-3 py-2.5 text-sm text-slate-700">
              <div className="font-semibold text-slate-900">From the line layout</div>
              <div className="mt-1">
                Position {s.slot.slot_no} · {s.slot.machine_type || "—"} · SMV {s.slot.smv?.toFixed?.(2) ?? s.slot.smv}
                {s.slot.operator_count > 1 ? ` · ${s.slot.operator_count} operators share it` : ""}
              </div>
              {s.efficiency != null ? (
                <div className="text-xs text-slate-500">Working at {s.efficiency}% efficiency on this operation right now.</div>
              ) : null}
              {s.capacity_100 ? (
                <div className="text-xs text-slate-500">At 100% efficiency one operator makes {s.capacity_100} pcs/hr.</div>
              ) : null}
              {s.skill?.level ? (
                <div className="mt-1 text-xs text-slate-600">
                  Skill match: {s.skill.level === "green" ? "good" : s.skill.level === "yellow" ? "partial" : "none"}
                  {s.skill.efficiency != null ? ` · graded ${s.skill.efficiency}%` : ""}
                  {s.skill.reason ? ` — ${s.skill.reason}` : ""}
                </div>
              ) : null}
            </section>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
