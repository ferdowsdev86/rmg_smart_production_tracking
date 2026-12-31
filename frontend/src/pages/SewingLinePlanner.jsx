import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Link, useSearchParams } from "react-router-dom";
import {
  ClipboardList,
  ListTree,
  Wand2,
  Save,
  ScanLine,
} from "lucide-react";

import api from "../lib/api";
import IotAssignDialog from "../components/lineplanner/IotAssignDialog";
import { useAuthStore } from "../store/useAuthStore";

// one colour per machine type (badge)
const TYPE_COLORS = [
  "#2563eb", "#059669", "#d97706", "#7c3aed", "#db2777", "#0891b2",
  "#ca8a04", "#dc2626", "#4f46e5", "#15803d", "#b45309", "#9333ea",
];
function colorFor(type, order) {
  const i = order.indexOf(type);
  return TYPE_COLORS[(i < 0 ? 0 : i) % TYPE_COLORS.length];
}

const SHAPES = [
  { v: "straight", label: "Straight 2-row" },
  { v: "u", label: "U-shape" },
  { v: "zigzag", label: "Zig-zag" },
];

// helper and iron positions need no machine
const NO_MACHINE = /HELP|IRON/i;

// the positions after one station got (or lost) its IoT device. Only that
// station changes: a device given to a second station stays on the first.
function withDevice(ops, slotNo, m) {
  const cleared = (o) => ({
    ...o,
    machine_no: null,
    machine_id: null,
    machine_actual_type: null,
    type_match: null,
    transfer: null,
    machine_missing: !NO_MACHINE.test(o.machine_type || ""),
  });
  return ops.map((o) => {
    if (o.slot_no === slotNo) {
      if (!m) return cleared(o);
      return {
        ...o,
        machine_no: m.machine_no,
        machine_id: m.id ?? null,
        machine_actual_type: m.machine_type || null,
        // a helper / iron position asks for no machine type, so nothing can mismatch
        type_match: m.type_match ? "compatible" : NO_MACHINE.test(o.machine_type || "") ? null : "mismatch",
        machine_missing: false,
        transfer: m.same_line === false ? { machine_no: m.machine_no, from_line: m.line_no } : null,
      };
    }
    return o;
  });
}

// the style, line and floor a layout is saved under (as the server reads them)
function layoutKey(result) {
  const { style = {}, line = {}, inputs = {} } = result || {};
  return {
    obm_id: Number(inputs.obm_id || style.obm_id || 0),
    line_no: Number(line.line_no || inputs.line_no || 0),
    floor: Number(line.floor || inputs.floor || 0),
  };
}

// the "machines matched" figures of the positions as they stand now
function summarise(ops) {
  const s = { positions: ops.length, assigned: 0, borrowed: 0, no_machine_needed: 0, unassigned: 0 };
  const short = {};
  ops.forEach((o) => {
    if (NO_MACHINE.test(o.machine_type || "")) s.no_machine_needed += 1;
    else if (o.machine_no) {
      s.assigned += 1;
      if (o.transfer) s.borrowed += 1;
    } else {
      s.unassigned += 1;
      const name = (o.machine_type || "").trim() || "?";
      short[name] = (short[name] || 0) + 1;
    }
  });
  return { ...s, short: Object.keys(short).sort().map((t) => ({ machine_type: t, count: short[t] })) };
}

// The width of an element as it is now. The Line Layout picks its shape from
// the room it really has (the sidebar takes part of a tablet's screen), not
// from the screen width.
function useElementWidth() {
  const [el, setEl] = useState(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!el) return undefined;
    setWidth(Math.round(el.getBoundingClientRect().width));
    const ro = new ResizeObserver(([e]) => setWidth(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [setEl, width];
}

export default function SewingLinePlanner() {
  const token = useAuthStore((s) => s.accessToken);
  const [styleId, setStyleId] = useState("");
  const [form, setForm] = useState({
    manpower: "",
    target_per_hour: "",
    efficiency: "",
    working_hours: "",
    shape: "straight",
    arrange: "bulletin", // by the bulletin's Layout ID when it has them, else auto balance
  });
  const [result, setResult] = useState(null);
  const [isSaved, setIsSaved] = useState(false); // the layout on screen is one that is saved
  const [dirty, setDirty] = useState(false); // device changes not saved yet
  const [iotSlot, setIotSlot] = useState(null); // station whose IoT device is being assigned
  // two serpentine columns when both fit, one list on a tablet, and on a
  // phone-sized card each station on two lines
  const [layoutRef, layoutWidth] = useElementWidth();
  const wide = layoutWidth >= 1180;
  const stack = layoutWidth < 600;
  const [punchDate, setPunchDate] = useState(() => new Date().toISOString().slice(0, 10));

  const stylesQ = useQuery({
    queryKey: ["lp-erp-styles"],
    queryFn: () => api.get("/line-planner/erp/styles/").then((r) => r.data),
    enabled: !!token,
  });
  const styles = stylesQ.data?.results ?? [];
  const style = styles.find((s) => String(s.obm_id) === String(styleId));

  const update = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  // choose a style: its bulletin's manpower, efficiency and hours fill the form
  function selectStyle(id) {
    setStyleId(id);
    setResult(null);
    setIsSaved(false);
    setDirty(false);
    const s = styles.find((x) => String(x.obm_id) === String(id));
    if (s)
      setForm((f) => ({
        ...f,
        manpower: s.total_manpower || "",
        efficiency: s.efficiency ? Math.round(s.efficiency) : "",
        working_hours: s.planed_working_hour || "",
      }));
    return s;
  }

  // show a saved layout, with the inputs it was made from
  function showSaved(d, id) {
    setResult(d.result);
    setIsSaved(true);
    setSavedStyle(String(id));
    setDirty(false);
    const inp = d.result.inputs || {};
    setForm((f) => ({
      ...f,
      manpower: inp.manpower ?? f.manpower,
      efficiency: inp.efficiency != null ? Math.round(inp.efficiency * 100) : f.efficiency,
      working_hours: inp.working_hours ?? f.working_hours,
      shape: inp.shape || f.shape,
      arrange: inp.arrange || f.arrange,
    }));
    toast.success(`Saved layout shown${d.layout_date ? ` · ${d.layout_date}` : ""}`);
    // the bulletin changed since the layout was saved: it was rearranged by
    // the Layout IDs the bulletin has now, each device with its process
    const sync = d.bulletin_sync;
    if (sync) {
      const parts = [`${sync.stations} stations`];
      if (sync.moved?.length) parts.push(`${sync.moved.length} device${sync.moved.length === 1 ? "" : "s"} moved with their process`);
      if (sync.new_stations?.length) parts.push(`new station ${sync.new_stations.join(", ")}`);
      if (sync.dropped?.length) parts.push(`without a station now: ${sync.dropped.map((x) => x.machine_no).join(", ")}`);
      toast(`Layout updated to the bulletin's Layout IDs · ${parts.join(" · ")}`, { icon: "🔄", duration: 8000 });
    }
  }
  // The layout is always read as it is saved now, and saved under today's
  // date by the server. The punch date only picks the day whose punches are
  // shown: sent along, it made a screen with another day in it (left open
  // overnight) read an older snapshot, without the devices saved since.
  const savedLayout = (s, id) =>
    api
      .get("/line-planner/erp/saved-layout/", {
        params: { obm_id: Number(id), line_no: s?.line_id ?? 0, floor: s?.floor_id ?? 0 },
      })
      .then((r) => r.data);

  // A style is opened with its saved layout: picked in the list, or named by
  // a bulletin's "Layout" button (/line-layout?style=<obm id>), a layout that
  // is saved for it is shown at once from the saved data and Generate layout
  // is off; a style without one waits for Generate layout.
  const [params] = useSearchParams();
  const linkedStyle = params.get("style");
  const opened = useRef(null); // the linked style that was opened
  const lookup = useRef(null); // the style being looked up
  const [opening, setOpening] = useState(false);
  const [savedStyle, setSavedStyle] = useState(null); // style that has a saved layout
  const [notSaved, setNotSaved] = useState(null); // style looked up and found without a saved layout
  const [lookupFailed, setLookupFailed] = useState(false);
  function openStyle(id) {
    const s = selectStyle(id);
    lookup.current = String(id);
    setSavedStyle(null);
    setNotSaved(null);
    setLookupFailed(false);
    setOpening(!!s);
    if (!s) return s;
    savedLayout(s, id)
      .then((d) => {
        if (lookup.current !== String(id)) return;
        if (d.saved && d.result) showSaved(d, id);
        else setNotSaved(String(id));
      })
      .catch(() => {
        if (lookup.current === String(id)) setLookupFailed(true);
      })
      .finally(() => {
        if (lookup.current === String(id)) setOpening(false);
      });
    return s;
  }
  useEffect(() => {
    if (!linkedStyle || opened.current === linkedStyle || !styles.length) return;
    opened.current = linkedStyle;
    if (!openStyle(linkedStyle)) {
      setStyleId("");
      toast.error("This style has no operation bulletin in this unit");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkedStyle, styles.length]);

  // Generate layout arranges the stations and gives each one a machine of
  // its type (the devices can then be changed station by station)
  const genMutation = useMutation({
    mutationFn: () =>
      api
        .post("/line-planner/erp/generate/", {
          obm_id: Number(styleId),
          manpower: form.manpower ? Number(form.manpower) : undefined,
          target_per_hour: form.target_per_hour ? Number(form.target_per_hour) : undefined,
          efficiency: form.efficiency ? Number(form.efficiency) / 100 : undefined,
          working_hours: form.working_hours ? Number(form.working_hours) : undefined,
          shape: form.shape,
          arrange: form.arrange,
          assign: true,
        })
        .then((r) => r.data),
    onSuccess: (data) => {
      setResult(data);
      setIsSaved(false);
      setDirty(false);
      toast.success(data.assign_summary ? `Layout generated · ${assignedText(data.assign_summary)}` : "Layout generated");
    },
    onError: (err) => toast.error(err?.response?.data?.detail || "Generate failed"),
  });

  // Another screen (a phone scanning on the line) can have the same layout
  // open. So a layout that is saved already never sends its devices with
  // Save layout — the stations keep what is stored — and a layout that was
  // never saved is refused when someone saved one meanwhile.
  function showStored(why) {
    toast(why, { icon: "🔄" });
    if (styleId) openStyle(styleId);
  }
  // persist: master + date-wise child + the IoT device of every station
  // (saves run one after another, so a quick second scan cannot be overwritten
  // by the save of the first)
  const saveMutation = useMutation({
    scope: { id: "lp-save-layout" },
    mutationFn: () =>
      api
        .post("/line-planner/erp/save-layout/", { result, expect_new: !isSaved, keep_devices: isSaved })
        .then((r) => r.data),
    onSuccess: (d) => {
      if (d.result) setResult(d.result);
      setIsSaved(true);
      setSavedStyle(String(styleId));
      setDirty(false);
      const devices = d.devices != null ? ` · ${d.devices} IoT device${d.devices === 1 ? "" : "s"}` : "";
      toast.success(`Layout saved · ${d.layout_date}${devices}`);
    },
    onError: (err) => {
      if (err?.response?.status === 409) return showStored("A layout was saved for this style on another screen — showing it");
      toast.error(err?.response?.data?.detail || "Save failed");
    },
  });

  // one station's IoT device of a saved layout: only that station is sent,
  // and the server changes it on the layout as it is stored now — so two
  // screens scanning different stations keep both devices. The answer is the
  // stored layout, shown once no other scan of this screen is on its way.
  const deviceSaves = useRef(0);
  const deviceMutation = useMutation({
    scope: { id: "lp-save-layout" },
    mutationFn: (v) =>
      api
        .post("/line-planner/erp/station-device/", { ...v.key, slot_no: v.slot_no, station_no: v.station_no, device: v.device })
        .then((r) => r.data),
    onSuccess: (d, v) => {
      deviceSaves.current -= 1;
      if (d.result && deviceSaves.current === 0 && String(layoutKey(d.result).obm_id) === String(styleId)) setResult(d.result);
      toast.success(`${v.note} · saved`);
    },
    onError: (err, v) => {
      deviceSaves.current -= 1;
      const status = err?.response?.status;
      if (status === 404 || status === 409) return showStored("This layout was changed on another screen — showing the saved one");
      // the station goes back to what it had: nothing was saved
      setResult((cur) => {
        const ops = cur?.operators ?? cur?.stations ?? [];
        const at = ops.find((o) => o.slot_no === v.slot_no);
        if (!at || String(at.machine_no || "") !== String(v.device?.machine_no || "")) return cur;
        const back = ops.map((o) => (o.slot_no === v.slot_no ? v.before : o));
        return { ...cur, operators: back, assign_summary: summarise(back) };
      });
      toast.error(`${err?.response?.data?.detail || "Save failed"} — station ${v.label} was not changed`);
    },
  });

  // one station gets its IoT device (scanned or picked), or loses it. On a
  // layout that is already saved the change is saved at once; a new layout
  // keeps it until Save layout.
  function assignDevice(slotNo, machine) {
    const ops = result?.operators ?? result?.stations ?? [];
    const slot = ops.find((o) => o.slot_no === slotNo);
    setIotSlot(null);
    if (!slot) return;
    if (machine ? String(slot.machine_no || "") === machine.machine_no : !slot.machine_no) return;
    const label = slot.layout_id ?? slot.slot_no;
    const also = machine
      ? ops.filter((o) => o.slot_no !== slotNo && String(o.machine_no || "") === machine.machine_no).map((o) => o.layout_id ?? o.slot_no)
      : [];
    const nextOps = withDevice(ops, slotNo, machine);
    const next = {
      ...result,
      operators: nextOps,
      transfers: nextOps
        .filter((o) => o.transfer)
        .map((o) => ({ station_no: o.station_no, slot_no: o.slot_no, ...o.transfer })),
      assign_summary: summarise(nextOps),
    };
    setResult(next);
    const note = machine
      ? `Station ${label} → device ${machine.machine_no}${also.length ? ` (also kept on station ${also.join(", ")})` : ""}`
      : `Station ${label}: device ${slot.machine_no} removed`;
    if (machine && !machine.type_match && !NO_MACHINE.test(slot.machine_type || ""))
      toast(`${machine.machine_no} is ${machine.machine_type || "of an unknown type"} — station ${label} asks for ${slot.machine_type}`, { icon: "⚠️" });
    if (isSaved) {
      const now = nextOps.find((o) => o.slot_no === slotNo);
      deviceSaves.current += 1;
      deviceMutation.mutate({
        key: layoutKey(result),
        slot_no: slotNo,
        station_no: slot.station_no,
        label,
        note,
        before: slot,
        device: machine
          ? {
              machine_no: now.machine_no,
              machine_id: now.machine_id,
              machine_actual_type: now.machine_actual_type,
              type_match: now.type_match,
              transfer: now.transfer,
            }
          : null,
      });
    } else {
      setDirty(true);
      toast.success(`${note} — press Save layout to keep it`);
    }
  }

  // one card per operator (= manpower). Fall back to stations for older responses.
  const operators = result?.operators ?? result?.stations ?? [];
  const typeOrder = useMemo(
    () => [...new Set(operators.map((s) => s.machine_type))],
    [operators]
  );
  const assignedCount = operators.filter((o) => o.machine_no).length;
  // the stations each device stands on now (a device can serve several)
  const usedBy = useMemo(() => {
    const m = {};
    operators.forEach((o) => {
      if (o.machine_no) (m[String(o.machine_no)] ||= []).push(o.layout_id ?? o.slot_no);
    });
    return m;
  }, [operators]);
  const iotOp = iotSlot == null ? null : operators.find((o) => o.slot_no === iotSlot) || null;
  // stations that need a machine, and how many of them still have no device
  const machineStations = operators.filter((o) => !NO_MACHINE.test(o.machine_type || ""));
  const needDevice = machineStations.filter((o) => !o.machine_no).length;

  // who works at each position, with the skill-matrix fit for its operation(s):
  // the employee the Operation Bulletin assigns to the row (positions arranged
  // by the bulletin send their row ids), else the date-wise machine punch
  const obmId = result?.inputs?.obm_id ?? null;
  const positionPayload = useMemo(
    () =>
      operators
        .filter((o) => o.machine_no || o.layout_id)
        .map((o) => ({
          key: o.slot_no,
          no: o.machine_no || null,
          machine_type: o.machine_type,
          operations: (o.operations || []).map((op) => ({
            id: o.layout_id ? op.id : undefined,
            operation_id: op.operation_id,
            operation_name: op.operation_name,
          })),
        })),
    [operators]
  );
  const operatorsQ = useQuery({
    queryKey: ["lp-erp-operators", punchDate, obmId, JSON.stringify(positionPayload)],
    queryFn: () =>
      api
        .post("/line-planner/erp/operators/", { date: punchDate, obm_id: obmId, machines: positionPayload })
        .then((r) => r.data),
    enabled: !!token && positionPayload.length > 0,
  });
  const operatorBySlot = operatorsQ.data?.operators || {};

  // serpentine layout: left = odd slots, right = even, input (slot 1/2) at bottom
  const [leftSlots, rightSlots] = useMemo(() => {
    const left = [];
    const right = [];
    operators.forEach((o, i) => (i % 2 === 0 ? left : right).push(o));
    return [left.slice().reverse(), right.slice().reverse()];
  }, [operators]);

  // machine summary: required vs available vs shortage per type. "Available"
  // comes from the server, which compares types by meaning (S/N = SNAL = SNLS).
  const requiredTypes = Object.keys(result?.machine_requirement || {}).sort().join("|");
  const machinesQ = useQuery({
    queryKey: ["lp-erp-machines", result?.line?.line_no, result?.line?.floor, requiredTypes],
    queryFn: () =>
      api
        .get("/line-planner/erp/machines/", {
          params: { line_no: result.line.line_no, floor: result.line.floor, types: requiredTypes || undefined },
        })
        .then((r) => r.data),
    enabled: !!token && !!result?.line?.line_no,
  });
  const summary = useMemo(() => {
    const req = result?.machine_requirement || {};
    const avail = machinesQ.data?.available_by_type || {};
    return Object.keys(req)
      .sort()
      .map((t) => {
        const a = avail[t];
        // null = helper / iron position: no machine to assign
        if (a === null) return { type: t, required: req[t], available: null, shortage: 0 };
        return { type: t, required: req[t], available: a ?? 0, shortage: Math.max(0, req[t] - (a ?? 0)) };
      });
  }, [result, machinesQ.data]);

  // a style whose layout is saved is shown from the saved data: nothing to generate
  const hasSaved = !!styleId && savedStyle === String(styleId);
  const canGenerate = !!styleId && !hasSaved && notSaved === String(styleId) && (form.manpower || form.target_per_hour || style);

  return (
    <div className="space-y-4">
      <header className="flex flex-col gap-1">
        <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900 sm:text-2xl">
          <ListTree className="h-6 w-6 text-primary" /> Sewing Line Layout Planner
        </h1>
        <p className="hidden text-sm text-slate-600 sm:block">
          Pick a style (live OB from <code>mbm_ie</code>): its saved layout is shown, or generate one — every
          station gets a machine of its type from <code>line_layout</code>. The style&apos;s operations are edited
          in the <Link to="/operation-bulletin" className="font-semibold text-teal-700 underline">Operation Bulletin</Link> menu.
        </p>
      </header>

      {/* inputs */}
      <div className="rounded-2xl border border-slate-200 bg-white p-3 shadow-card sm:p-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-6">
          <label className="col-span-2 flex flex-col gap-1 sm:col-span-4 xl:col-span-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Style (OB)</span>
            <select
              value={styleId}
              onChange={(e) => {
                opened.current = linkedStyle; // a style picked by hand is not reopened from the link
                openStyle(e.target.value);
              }}
              className={inputCls}
            >
              <option value="">{stylesQ.isLoading ? "Loading…" : "Select style…"}</option>
              {styles.map((s) => (
                <option key={s.obm_id} value={s.obm_id}>
                  {s.stl_no} · {s.buyer_name} · {s.hr_line_name} ({s.hr_floor_name})
                </option>
              ))}
            </select>
          </label>
          <Field label="Manpower"><input type="number" value={form.manpower} onChange={update("manpower")} disabled={hasSaved} className={inputCls} placeholder="e.g. 46" /></Field>
          <Field label="or Target/hr"><input type="number" value={form.target_per_hour} onChange={update("target_per_hour")} disabled={hasSaved} className={inputCls} placeholder="optional" /></Field>
          <Field label="Efficiency %"><input type="number" value={form.efficiency} onChange={update("efficiency")} disabled={hasSaved} className={inputCls} placeholder="60" /></Field>
          <Field label="Working hrs"><input type="number" value={form.working_hours} onChange={update("working_hours")} disabled={hasSaved} className={inputCls} placeholder="8" /></Field>
        </div>
        <div className="mt-3 grid grid-cols-2 items-end gap-2 md:flex md:flex-wrap">
          <Field label="Line shape" className="md:w-44">
            <select value={form.shape} onChange={update("shape")} disabled={hasSaved} className={inputCls}>
              {SHAPES.map((s) => <option key={s.v} value={s.v}>{s.label}</option>)}
            </select>
          </Field>
          <Field label="Arrange by" className="md:w-56">
            <select value={form.arrange} onChange={update("arrange")} disabled={hasSaved} className={inputCls} title="Bulletin layout ID: every operation row sits at the position its Layout ID names. Auto balance: the planner groups and orders the operations itself.">
              <option value="bulletin">Bulletin layout ID</option>
              <option value="auto">Auto balance</option>
            </select>
          </Field>
          <div className="col-span-2 grid grid-cols-2 gap-2 sm:flex sm:flex-wrap md:ml-auto [&>*]:justify-center">
            {styleId ? (
              <Link to={`/operation-bulletin?edit=${styleId}`} className={btnSecondary} title="Open this style's operation bulletin">
                <ClipboardList className="h-4 w-4" /> Operation Bulletin
              </Link>
            ) : null}
            <button
              type="button"
              disabled={!canGenerate || genMutation.isPending}
              onClick={() => genMutation.mutate()}
              className={operators.length ? btnSecondary : btnPrimary}
              title={hasSaved ? "A layout is already saved for this style — it is shown from the saved data" : "Arrange the stations and give each one a machine of its type"}
            >
              <Wand2 className="h-4 w-4" /> Generate layout
            </button>
            <button type="button" disabled={!operators.length || saveMutation.isPending} onClick={() => saveMutation.mutate()} className={btnPrimary}>
              <Save className="h-4 w-4" /> Save layout
            </button>
          </div>
        </div>
        {hasSaved ? (
          <p className="mt-2 text-xs text-slate-500">
            A layout is saved for this style, so it is shown from the saved data and <b>Generate layout</b> is off.
            A station&apos;s IoT device can still be changed — the change is saved to the layout.
          </p>
        ) : null}
      </div>

      {result ? (
        <>
          {/* metrics */}
          <div className="grid grid-cols-3 gap-2 sm:gap-3 lg:grid-cols-6">
            <Metric label="Total SMV" value={result.total_smv} />
            <Metric label="Target / hr" value={result.target_per_hour} />
            <Metric label="Day target" value={result.day_target} />
            <Metric
              label="Operators"
              value={`${assignedCount}/${result.manpower_used}`}
              tone={assignedCount >= result.manpower_used ? "text-emerald-700" : "text-slate-800"}
            />
            <Metric label="Line balance %" value={`${result.balance_pct}%`} tone={result.balance_pct >= 75 ? "text-emerald-700" : result.balance_pct >= 50 ? "text-amber-700" : "text-rose-700"} />
            <Metric label="Bottleneck" value={`Stn ${result.bottleneck_station}`} tone="text-rose-700" />
          </div>

          <ArrangeNote result={result} />

          {result.assign_summary ? <AssignNote summary={result.assign_summary} /> : null}

          {result.transfers?.length ? (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
              <b>Transfer suggestions:</b>{" "}
              {result.transfers.map((t) => `Borrow ${t.machine_no} from Line ${t.from_line} (Opr ${t.slot_no ?? t.station_no})`).join(" · ")}
            </div>
          ) : null}

          {/* Line Layout table (serpentine two-column floor view) */}
          <div ref={layoutRef} className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
            <div className="flex flex-col gap-2 bg-gradient-to-r from-cyan-500 to-teal-500 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
              <span className="whitespace-nowrap text-center text-base font-bold tracking-wide text-white sm:text-left">
                Line Layout
              </span>
              <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-xs text-cyan-50">
                <span>{result.style?.stl_no} · {result.style?.hr_line_name} · {operators.length} {result.arranged_by === "bulletin" ? "stations" : "operators"}</span>
                <label className="flex items-center gap-1">
                  <span className="uppercase tracking-wide">Punch date</span>
                  <input
                    type="date"
                    value={punchDate}
                    onChange={(e) => setPunchDate(e.target.value)}
                    className="rounded bg-white/90 px-2 py-1 text-slate-800"
                  />
                </label>
              </div>
            </div>
            {/* skill-match legend */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-slate-100 bg-slate-50 px-4 py-1.5 text-[10px] text-slate-500">
              <span className="font-semibold uppercase tracking-wide text-slate-400">Skill match</span>
              <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-emerald-500" /> Top skill</span>
              <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-amber-500" /> Set · not top skill</span>
              <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-rose-500" /> No skill match</span>
              <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-slate-300" /> Not in matrix</span>
            </div>
            {/* IoT devices: how many stations have one, and how to give one */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-slate-100 px-4 py-1.5 text-[11px] text-slate-600">
              <span className="inline-flex items-center gap-1 font-semibold text-teal-700">
                <ScanLine className="h-3.5 w-3.5" /> IoT devices {machineStations.length - needDevice}/{machineStations.length}
              </span>
              <span className="text-slate-500">
                Tap the scan button of a station to scan the machine&apos;s QR label or pick the device from the list.
              </span>
              {needDevice ? <span className="rounded bg-rose-100 px-1.5 py-0.5 font-semibold text-rose-700">{needDevice} without a device</span> : null}
            </div>
            {wide ? (
              // serpentine two-column floor view
              <div className="grid grid-cols-2 divide-x divide-slate-200">
                {[leftSlots, rightSlots].map((slots, i) => (
                  <LayoutColumn
                    key={i}
                    slots={slots}
                    color={colorFor}
                    typeOrder={typeOrder}
                    operatorBySlot={operatorBySlot}
                    operatorsLoading={operatorsQ.isFetching}
                    punchDate={punchDate}
                    onIot={setIotSlot}
                usedBy={usedBy}
                  />
                ))}
              </div>
            ) : (
              // tablet / phone: one list in station order
              <LayoutColumn
                slots={operators}
                color={colorFor}
                typeOrder={typeOrder}
                operatorBySlot={operatorBySlot}
                operatorsLoading={operatorsQ.isFetching}
                punchDate={punchDate}
                onIot={setIotSlot}
                usedBy={usedBy}
                stack={stack}
              />
            )}
          </div>

          {/* device changes of a layout that is not saved yet */}
          {dirty ? (
            <div className="sticky bottom-[4.5rem] z-20 flex md:bottom-2 flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900 shadow-lg">
              <span>
                <b>Not saved yet.</b>
                <span className="hidden sm:inline"> The dashboards use the saved layout — save it to keep the device changes.</span>
              </span>
              <button type="button" disabled={saveMutation.isPending} onClick={() => saveMutation.mutate()} className={btnPrimary}>
                <Save className="h-4 w-4" /> Save layout
              </button>
            </div>
          ) : null}

          {/* machine summary */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-card">
            <h3 className="mb-2 text-sm font-semibold text-slate-800">Machine summary</h3>
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead className="text-left text-[10px] uppercase text-slate-400">
                  <tr><th className="py-1 pr-6">Type</th><th className="px-4 text-right">Req</th><th className="px-4 text-right">Avail</th><th className="px-4 text-right">Short</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {summary.map((s) => (
                    <tr key={s.type}>
                      <td className="py-1 pr-6 font-medium text-slate-700">
                        <span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm align-middle" style={{ background: colorFor(s.type, typeOrder) }} />
                        {s.type}
                      </td>
                      <td className="px-4 text-right tabular-nums">{s.required}</td>
                      <td className="px-4 text-right tabular-nums">{s.available === null ? <span className="text-slate-400">not needed</span> : s.available}</td>
                      <td className={`px-4 text-right tabular-nums font-semibold ${s.shortage ? "text-rose-600" : "text-emerald-600"}`}>{s.shortage || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      ) : (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white px-4 py-12 text-center text-sm text-slate-500">
          {opening ? (
            "Looking for a saved layout…"
          ) : style && lookupFailed ? (
            <>Could not check whether a layout is saved for <b>{style.stl_no}</b> — pick the style again.</>
          ) : style && notSaved === String(styleId) ? (
            <>No layout is saved for <b>{style.stl_no}</b> yet — click <b>Generate layout</b> to build it, then <b>Save layout</b>.</>
          ) : (
            <>Select a style: a saved layout is shown at once, otherwise click <b>Generate layout</b> to build it.</>
          )}
        </div>
      )}

      {iotOp ? (
        <IotAssignDialog
          key={iotOp.slot_no}
          slot={iotOp}
          lineNo={result?.line?.line_no}
          floor={result?.line?.floor}
          usedBy={usedBy}
          onAssign={(m) => assignDevice(iotOp.slot_no, m)}
          onClose={() => setIotSlot(null)}
        />
      ) : null}
    </div>
  );
}

// one serpentine column of the Line Layout table (dense, GSD-style grid)
// a station on one line: machine | operation | IoT device | SMV | employee
const ROW_WIDE = "grid grid-cols-[84px_minmax(0,1fr)_96px_30px_minmax(0,150px)] items-center gap-x-2";
// a station on two lines (phone, or a tablet with the menu open): machine |
// operation with its SMV (the name wraps instead of being cut), then IoT
// device | employee
const ROW_STACK = "grid grid-cols-[92px_minmax(0,1fr)] items-center gap-x-2 gap-y-1.5";

// skill-match colour indicator (red / yellow / green)
const SKILL_STYLE = {
  green: { bar: "#22c55e", chip: "bg-emerald-500", soft: "bg-emerald-50 text-emerald-700", label: "Top skill" },
  yellow: { bar: "#f59e0b", chip: "bg-amber-500", soft: "bg-amber-50 text-amber-700", label: "Set · not top" },
  red: { bar: "#ef4444", chip: "bg-rose-500", soft: "bg-rose-50 text-rose-600", label: "No skill" },
};

function LayoutColumn({ slots, color, typeOrder, operatorBySlot, operatorsLoading, punchDate, onIot, usedBy, stack = false }) {
  return (
    <div className={`min-w-0 ${stack ? "" : "px-3"}`}>
      {stack ? null : (
        <div className={`${ROW_WIDE} sticky top-0 z-10 border-b border-slate-200 bg-slate-50 px-1 py-1.5 text-[10px] font-bold uppercase tracking-wide text-slate-500`}>
          <span className="text-center">Machine</span>
          <span>Operation</span>
          <span className="text-center">IoT device</span>
          <span className="text-right">SMV</span>
          <span className="pl-1">Employee</span>
        </div>
      )}
      <div>
        {slots.map((op, idx) => (
          <StationRow
            key={op.slot_no}
            op={op}
            zebra={idx % 2 === 1}
            color={color(op.machine_type, typeOrder)}
            operator={operatorBySlot[op.slot_no] ?? null}
            operatorsLoading={operatorsLoading}
            punchDate={punchDate}
            onIot={onIot}
            usedBy={usedBy}
            stack={stack}
          />
        ))}
        {slots.length === 0 ? <div className="py-8 text-center text-xs text-slate-400">—</div> : null}
      </div>
    </div>
  );
}

function StationRow({ op, color, operator, operatorsLoading, punchDate, zebra, onIot, usedBy, stack }) {
  const shared = op.operator_count > 1;
  const isHelper = /HELP/i.test(op.machine_type || "");
  const rowBg = op.is_bottleneck ? "bg-rose-50" : zebra ? "bg-slate-50/60" : "bg-white";
  return (
    <div className={`${stack ? `${ROW_STACK} px-2 py-2` : `${ROW_WIDE} px-1 py-1.5`} border-b border-slate-100 ${rowBg}`}>
      {/* Machine */}
      <div className="flex items-center gap-1.5">
        <MachineIcon badge={op.layout_id ?? op.slot_no} />
        <div className="flex min-w-0 flex-col items-start gap-0.5">
          <span className="rounded px-1 py-px text-[9px] font-bold uppercase leading-tight text-white" style={{ background: color }}>
            {op.machine_type}
          </span>
        </div>
      </div>

      {/* Operation(s) + employee type */}
      <div className="min-w-0">
        {stack ? op.operations.map((o, i) => (
          <div key={`${o.id}-${i}`} className="flex items-start justify-between gap-2 text-[13px] leading-5 text-slate-700">
            <span className="min-w-0 break-words">{o.operation_name}</span>
            <span className="shrink-0 tabular-nums text-slate-600">{o.smv}</span>
          </div>
        )) : op.operations.map((o, i) => (
          <div key={`${o.id}-${i}`} className="truncate text-[13px] leading-5 text-slate-700" title={`${o.operation_name} · ${o.smv}${o.also_at?.length ? ` · same process also at layout ${o.also_at.join(", ")}` : ""}`}>
            {o.operation_name}
            {o.also_at?.length && op.operations.length > 1 ? <span className="ml-1.5 text-[10px] text-slate-400">also at {o.also_at.join(", ")}</span> : null}
          </div>
        ))}
        <div className="flex items-center gap-1 text-[9px] leading-3 text-slate-400">
          <span className={`rounded px-1 py-px font-semibold uppercase ${isHelper ? "bg-violet-100 text-violet-600" : "bg-sky-100 text-sky-700"}`}>
            {isHelper ? "Helper" : "Operator"}
          </span>
          {op.layout_id ? (
            op.operations.length === 1 && op.operations[0].also_at?.length ? (
              <span className="text-[10px] text-slate-500" title="The same process is also done at these layout IDs">also at {op.operations[0].also_at.join(", ")}</span>
            ) : null
          ) : shared ? (
            <span>Stn {op.station_no} · opr {op.sub_index}/{op.operator_count}</span>
          ) : null}
        </div>
      </div>

      {/* IoT device of the station: scan it or pick it from the list */}
      <div className={stack ? "col-start-1 row-start-2" : ""}>
        <IotCell op={op} isHelper={NO_MACHINE.test(op.machine_type || "")} onClick={() => onIot?.(op.slot_no)} tall={stack} usedBy={usedBy} />
      </div>

      {/* SMV(s) — beside each operation name when the station takes two lines */}
      {stack ? null : (
        <div className="text-right">
          {op.operations.map((o, i) => (
            <div key={`${o.id}-${i}`} className="text-[13px] leading-5 tabular-nums text-slate-600">{o.smv}</div>
          ))}
        </div>
      )}

      {/* Employee: the bulletin's own assignment, else the machine punch of the date */}
      <div className={`min-w-0 ${stack ? "col-start-2 row-start-2" : ""}`}>
        <OperatorCell operator={operator} loading={operatorsLoading} hasMachine={!!op.machine_no} punchDate={punchDate} />
      </div>
    </div>
  );
}

function MachineIcon({ badge }) {
  return (
    <div className="relative flex-shrink-0">
      <svg width="34" height="28" viewBox="0 0 46 38" fill="none" aria-hidden="true">
        <rect x="3" y="29" width="40" height="6" rx="2" fill="#cbd5e1" />
        <rect x="8" y="13" width="7" height="18" rx="2" fill="#e2e8f0" />
        <rect x="8" y="12" width="31" height="7" rx="3" fill="#e2e8f0" />
        <rect x="32" y="12" width="7" height="14" rx="2" fill="#cbd5e1" />
        <rect x="35" y="26" width="1.6" height="4" fill="#94a3b8" />
        <rect x="17" y="7" width="3" height="6" rx="1" fill="#f59e0b" />
        <circle cx="12" cy="22" r="2" fill="#94a3b8" />
      </svg>
      <span className="absolute -left-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded bg-teal-500 px-0.5 text-[9px] font-bold leading-none text-white shadow">
        {badge}
      </span>
    </div>
  );
}

// How the positions were arranged: by the bulletin's Layout ID, or balanced
// automatically (and why, when the bulletin could not be followed).
function ArrangeNote({ result }) {
  const ids = result.layout_ids;
  if (result.arranged_by === "bulletin") {
    const ops = result.operators || [];
    const multi = ops.filter((o) => (o.operations || []).length > 1).length;
    const repeated = ops.filter((o) => (o.operations || []).some((x) => x.also_at?.length)).length;
    return (
      <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-2 text-sm text-sky-900">
        <b>Arranged as per the Operation Bulletin:</b> {result.station_count} layout IDs in the bulletin = {result.station_count}{" "}
        stations, each at its Layout ID.{" "}
        {multi ? `${multi} station${multi === 1 ? " has" : "s have"} more than one process. ` : ""}
        {repeated
          ? `${repeated} stations do a process that is also at other layout IDs ("also at …"); such a process counts once, so total SMV is ${result.total_smv}${
              result.bulletin_smv_sum && result.bulletin_smv_sum !== result.total_smv ? ` (the bulletin's row total is ${result.bulletin_smv_sum})` : ""
            }.`
          : ""}
      </div>
    );
  }
  if (!ids || result.inputs?.arrange === "auto") return null;
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
      <b>Balanced automatically:</b>{" "}
      {ids.with_id
        ? `only ${ids.with_id} of ${ids.total} operations in this bulletin have a Layout ID.`
        : "this bulletin has no Layout ID on its operations."}{" "}
      Fill the Layout ID column in the Operation Bulletin to arrange the line by it.
    </div>
  );
}

function assignedText(sm) {
  const need = sm.positions - sm.no_machine_needed;
  return `${sm.assigned} of ${need} positions got a machine of their type`;
}

// How many positions have a machine of their own type, and which machine
// types the line is short of.
function AssignNote({ summary: sm }) {
  const ok = !sm.unassigned;
  return (
    <div className={`rounded-xl border px-4 py-2 text-sm ${ok ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-rose-200 bg-rose-50 text-rose-800"}`}>
      <b>Machines matched by type:</b> {assignedText(sm)}
      {sm.borrowed ? ` (${sm.borrowed} borrowed from another line)` : ""}
      {sm.no_machine_needed ? ` · ${sm.no_machine_needed} helper / iron positions need no machine` : ""}.
      {ok ? null : (
        <>
          {" "}
          <b>Still without a machine:</b> {sm.short.map((x) => `${x.machine_type} × ${x.count}`).join(", ")}. No free machine of
          these types is recorded on the line — give each of these stations its device with the <b>Scan</b> button
          in the IoT device column, and set the machine&apos;s real type in <b>Machine List</b>.
        </>
      )}
    </div>
  );
}

// The station's IoT device (the machine number the device reports under) with
// the scan button: tap to scan the machine's QR label or pick from the list.
function IotCell({ op, isHelper, onClick, tall, usedBy }) {
  const label = op.layout_id ?? op.slot_no;
  // the other stations that have the same device
  const also = op.machine_no ? (usedBy?.[String(op.machine_no)] || []).filter((st) => String(st) !== String(label)) : [];
  const base =
    `flex ${tall ? "h-10" : "h-8"} w-full items-center justify-center gap-1.5 rounded-lg border px-1.5 text-xs font-bold tabular-nums transition focus:outline-none focus:ring-2 focus:ring-teal-300`;
  if (op.machine_no) {
    const off = op.type_match === "mismatch";
    return (
      <div className="flex flex-col items-stretch gap-0.5">
        <button
          type="button"
          onClick={onClick}
          aria-label={`Station ${label}: IoT device ${op.machine_no} — change`}
          title={`Device ${op.machine_no}${op.machine_actual_type ? ` · ${op.machine_actual_type}` : ""} — tap to scan or pick another`}
          className={`${base} ${off ? "border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100" : "border-teal-300 bg-teal-50 text-teal-900 hover:bg-teal-100"}`}
        >
          <ScanLine className="h-4 w-4 shrink-0" />
          {op.machine_no}
        </button>
        {off || op.transfer ? (
          <span className="truncate text-center text-[9px] font-semibold leading-tight text-amber-700">
            {op.transfer ? `from line ${op.transfer.from_line}` : `${op.machine_actual_type || "other type"} ≠ ${op.machine_type}`}
          </span>
        ) : null}
        {also.length ? (
          <span className="truncate text-center text-[9px] font-semibold leading-tight text-slate-500" title={`Device ${op.machine_no} is also on station ${also.join(", ")}`}>
            also St {also.join(", ")}
          </span>
        ) : null}
      </div>
    );
  }
  const tone = op.machine_missing
    ? "border-dashed border-rose-300 bg-rose-50 text-rose-700 hover:bg-rose-100"
    : isHelper
      ? "border-dashed border-slate-200 bg-white text-slate-400 hover:bg-slate-50"
      : "border-dashed border-teal-300 bg-white text-teal-700 hover:bg-teal-50";
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`Station ${label}: assign an IoT device`}
      title={isHelper ? "No machine needed here — tap to give it a device anyway" : "Scan the machine's QR label or pick the device from the list"}
      className={`${base} ${tone}`}
    >
      <ScanLine className="h-4 w-4 shrink-0" />
      {isHelper ? "—" : "Scan"}
    </button>
  );
}

function OperatorCell({ operator, loading, hasMachine, punchDate }) {
  if (!operator) {
    if (loading) return <span className="text-[10px] text-slate-400">…</span>;
    return hasMachine
      ? <span className="text-[10px] text-slate-400">no punch</span>
      : <span className="text-[11px] text-slate-300">—</span>;
  }
  const from = operator.source === "bulletin"
    ? "Assigned in the Operation Bulletin"
    : `Punched into this machine on ${punchDate}`;

  const skill = operator.skill || {};
  const sty = SKILL_STYLE[skill.level] || null;         // null = ungraded
  const top = skill.top_skill;
  const assigned = skill.assigned_skill;

  return (
    <div className="flex items-stretch gap-1.5" title={`${operator.name} · ${operator.operator_id} · ${from}`}>
      {/* colour indicator: red = no skill, yellow = not top, green = top skill */}
      <span
        className="w-1 flex-shrink-0 rounded-full"
        style={{ background: sty ? sty.bar : "#cbd5e1" }}
        title={sty ? sty.label : "Not in skill matrix"}
      />
      <OperatorAvatar name={operator.name} photo={operator.photo_url} />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="truncate text-[11px] font-semibold text-slate-800" title={operator.name}>{operator.name}</div>
        <div className="flex flex-wrap items-center gap-x-1 gap-y-0.5">
          {operator.designation ? <span className="truncate text-[9px] text-slate-500">{operator.designation}</span> : null}
          {operator.grade ? <span className="rounded bg-slate-100 px-1 text-[8px] font-semibold text-slate-500">{operator.grade}</span> : null}
        </div>
        {/* skill status pill */}
        <div className="mt-0.5 flex items-center gap-1">
          {sty ? (
            <span className={`rounded px-1 text-[8px] font-bold uppercase leading-tight text-white ${sty.chip}`}>
              {skill.similar ? "Similar" : sty.label}
            </span>
          ) : (
            <span className="rounded bg-slate-100 px-1 text-[8px] font-semibold uppercase text-slate-400">no matrix</span>
          )}
          {assigned?.efficiency != null ? (
            <span className={`rounded px-1 text-[8px] font-bold ${sty ? sty.soft : "bg-slate-100 text-slate-500"}`}>{assigned.efficiency}%</span>
          ) : operator.efficiency != null ? (
            <span className="rounded bg-slate-100 px-1 text-[8px] font-bold text-slate-500">{operator.efficiency}%</span>
          ) : null}
        </div>
        {/* top skill reference */}
        {top?.operation_name ? (
          <div className="truncate text-[8px] text-slate-400" title={`Top skill: ${top.operation_name}${top.efficiency != null ? ` · ${top.efficiency}%` : ""}`}>
            ★ {top.operation_name}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function OperatorAvatar({ name, photo }) {
  const [err, setErr] = useState(false);
  const initials = (name || "?")
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
  if (photo && !err) {
    return (
      <img
        src={photo}
        onError={() => setErr(true)}
        alt={name}
        className="h-7 w-7 flex-shrink-0 rounded object-cover ring-1 ring-slate-200"
      />
    );
  }
  return (
    <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded bg-slate-200 text-[10px] font-bold text-slate-600">
      {initials}
    </span>
  );
}

const inputCls = "w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-300 disabled:bg-slate-100 disabled:text-slate-500";
const btnPrimary = "inline-flex items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50";
const btnSecondary = "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50";

function Field({ label, className = "", children }) {
  return (
    <label className={`flex flex-col gap-1 ${className}`}>
      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</span>
      {children}
    </label>
  );
}

function Metric({ label, value, tone }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-center shadow-sm">
      <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`text-[18px] font-bold tabular-nums ${tone || "text-slate-800"}`}>{value}</div>
    </div>
  );
}
