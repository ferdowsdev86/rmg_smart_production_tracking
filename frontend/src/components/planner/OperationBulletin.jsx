import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ClipboardList,
  Copy,
  FolderOpen,
  GripVertical,
  ListPlus,
  Maximize2,
  Minimize2,
  RefreshCw,
  Save,
  Search,
  Trash2,
  UserCheck,
  X,
} from "lucide-react";

import api from "../../lib/api";
import { useAuthStore } from "../../store/useAuthStore";

/**
 * Operation Bulletin form — the ERP's "Add / Edit Operation Breakdown" screen
 * (erp.mbm.group/industrial_engineering/operation-breakdown). Same fields,
 * same calculations, same tables: Save / Update writes to the ERP operation
 * breakdown. With an obmId it edits that bulletin; without one it is a new
 * bulletin for the active unit. With copyFrom (and no obmId) the new bulletin
 * starts as a copy of that one — same buyer, line, figures and operations —
 * and the user picks the style it is for before saving.
 */

export const num = (v) => {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : 0;
};
export const show = (v) => (v === null || v === undefined ? "" : v);
export const sum = (ops, key) => ops.reduce((t, o) => t + num(o[key]), 0);

/** Machine requirement: OP per sewing machine, HP per manual machine, laid out
 *  in three name / total column pairs as the ERP prints it. */
export function machineRequirement(ops, manual) {
  const group = (rows, key) => {
    const by = new Map();
    rows.forEach((o) => {
      const g = by.get(o.mc_id) || { mc_id: Number(o.mc_id), name: o.machine_name, total: 0 };
      g.total += num(o[key]);
      by.set(o.mc_id, g);
    });
    return [...by.values()]
      .map((g) => ({ ...g, total: Math.round(g.total) }))
      .sort((a, b) => a.mc_id - b.mc_id);
  };
  const op = group(ops.filter((o) => !manual.has(Number(o.mc_id))), "op");
  const hp = group(ops.filter((o) => manual.has(Number(o.mc_id))), "hp");
  const cols = [[], [], []];
  [...op, ...hp].forEach((item, i) => cols[i % 3].push(item));
  return {
    cols,
    rows: Math.max(...cols.map((c) => c.length)),
    opTotal: op.reduce((t, g) => t + g.total, 0),
    hpTotal: hp.reduce((t, g) => t + g.total, 0),
  };
}

const BLANK_MASTER = {
  buyer_id: "", style_id: "", style_name: "", line_id: "", order_qty: "",
  efficiency: "", planed_working_hour: "", total_manpower: "", planed_target: "",
  target_hndrd_eff_ten_hrs: 0, target_given_eff_ten_hrs: 0, target_given_eff_one_hrs: 0,
  no_of_operator: 0, no_of_helper: 0, machine_smv: 0, manual_smv: 0, total_smv: 0,
  pitch_time: 0,
};

let keySeq = 0;
const newKey = () => `n${++keySeq}`;

function withSerial(parts) {
  let sl = 0;
  return parts.map((p) => ({
    ...p,
    operations: p.operations.map((o) => ({ ...o, sl: ++sl })),
  }));
}

/** The ERP's "Confirm SMV": SMV totals, pitch time, targets, TML and AML. */
function confirmSmv(master, parts, manual) {
  const ops = parts.flatMap((p) => p.operations);
  const total = sum(ops, "smv").toFixed(2);
  const manualSmv = sum(ops.filter((o) => manual.has(Number(o.mc_id))), "smv").toFixed(2);
  const m = {
    ...master,
    total_smv: total,
    manual_smv: manualSmv,
    machine_smv: (num(total) - num(manualSmv)).toFixed(2),
  };
  const manpower = num(m.total_manpower);
  const hours = num(m.planed_working_hour);
  const eff = num(m.efficiency) / 100;
  m.pitch_time = num(total) > 0 && manpower > 0 ? (num(total) / manpower).toFixed(3) : 0;

  if (!(num(total) > 0 && manpower > 0 && hours > 0)) {
    m.target_hndrd_eff_ten_hrs = 0;
    m.target_given_eff_ten_hrs = 0;
    m.target_given_eff_one_hrs = 0;
    return [m, parts];
  }
  m.target_hndrd_eff_ten_hrs = Math.round((manpower * 60 * hours) / num(total));
  m.target_given_eff_ten_hrs = eff > 0 ? Math.round(m.target_hndrd_eff_ten_hrs * eff) : 0;
  m.target_given_eff_one_hrs =
    m.target_given_eff_ten_hrs > 0 ? Math.round(m.target_given_eff_ten_hrs / hours) : 0;

  const pitch = num(m.pitch_time);
  const perHour = m.target_given_eff_one_hrs;
  const next = parts.map((p) => ({
    ...p,
    operations: p.operations.map((o) => ({
      ...o,
      tml: num(o.smv) > 0 && pitch > 0 ? (num(o.smv) / pitch).toFixed(3) : "",
      aml: num(o.smv) > 0 && perHour > 0 ? ((num(o.smv) * perHour) / 60).toFixed(2) : "",
    })),
  }));
  return [m, next];
}

/** Helpers = whole HP of all rows; operators = manpower − helpers. */
function withHeads(master, parts) {
  const helpers = parseInt(sum(parts.flatMap((p) => p.operations), "hp"), 10) || 0;
  return {
    ...master,
    no_of_helper: helpers,
    no_of_operator: num(master.total_manpower) - helpers,
  };
}

/** A new bulletin's starting state copied from a stored one: everything but
 *  the style (a style + line has only one bulletin) and its order quantity. */
function copyOf(source, unit) {
  const m = source.master;
  return {
    master: {
      ...BLANK_MASTER,
      hr_unit_id: unit.id,
      unit_name: unit.name,
      buyer_id: m.buyer_id,
      line_id: m.line_id,
      ...Object.fromEntries(COPIED_FIGURES.map((k) => [k, m[k] ?? BLANK_MASTER[k]])),
    },
    parts: source.parts.map((p) => ({
      part_id: p.part_id,
      part_name: p.part_name,
      // Keep the required machine type (mc_id), never a physical device.
      operations: p.operations.map(({
        id, machine_id, machine_no, machine_actual_type, iot_device_id, device_id, type_match, transfer, ...o
      }) => ({ ...o, _key: newKey() })),
    })),
  };
}

export default function OperationBulletin({ obmId, copyFrom, onSaved, onBack }) {
  const isNew = !obmId;
  const isCopy = isNew && !!copyFrom;
  const sourceId = obmId || (isCopy ? copyFrom : null);
  const token = useAuthStore((s) => s.accessToken);
  const readOnly = useAuthStore((s) => s.displayOnly);
  const unitId = useAuthStore((s) => s.unitId);
  const qc = useQueryClient();

  const bulletinQ = useQuery({
    queryKey: ["lp-bulletin", String(sourceId)],
    queryFn: () => api.get(`/line-planner/erp/bulletin/${sourceId}/`).then((r) => r.data),
    enabled: !!token && !!sourceId,
  });
  const attrsQ = useQuery({
    queryKey: ["lp-bulletin-attributes", String(unitId)],
    queryFn: () => api.get("/line-planner/erp/bulletin-attributes/").then((r) => r.data),
    enabled: !!token,
    staleTime: 10 * 60 * 1000,
  });
  const attrs = attrsQ.data || {};
  const manual = useMemo(() => new Set(attrs.manual_mc_ids || [59, 60]), [attrs.manual_mc_ids]);

  const [master, setMaster] = useState(null);
  const [parts, setParts] = useState([]);
  const [removedIds, setRemovedIds] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [collapsed, setCollapsed] = useState({});
  const [filter, setFilter] = useState(EMPTY_FILTER);
  const [partPick, setPartPick] = useState("");
  const [picker, setPicker] = useState(null); // part index whose operations are being picked
  const [confirm, setConfirm] = useState(null); // {title, text, run, action}
  const tableRef = useRef(null);
  const copied = useRef(false);

  // (re)load the editable copy whenever the stored bulletin arrives
  useEffect(() => {
    const d = bulletinQ.data;
    if (!d || isNew) return;
    setMaster({ ...d.master });
    setParts(
      d.parts.map((p) => ({
        ...p,
        operations: p.operations.map((o) => ({ ...o, _key: `c${o.id}` })),
      }))
    );
    setRemovedIds([]);
    setDirty(false);
    setCollapsed({});
    setFilter(EMPTY_FILTER);
    setPicker(null);
  }, [bulletinQ.data, isNew]);

  // a new bulletin starts blank, in the active unit
  useEffect(() => {
    if (!isNew || isCopy || master || !attrs.unit) return;
    setMaster({ ...BLANK_MASTER, hr_unit_id: attrs.unit.id, unit_name: attrs.unit.name });
  }, [isNew, isCopy, master, attrs.unit]);

  // a copy starts from the source bulletin, once (a later refetch of the
  // source must not overwrite what the user has edited)
  useEffect(() => {
    if (!isCopy || copied.current || !bulletinQ.data || !attrs.unit) return;
    copied.current = true;
    const start = copyOf(bulletinQ.data, attrs.unit);
    setMaster(start.master);
    setParts(withSerial(start.parts));
  }, [isCopy, bulletinQ.data, attrs.unit]);

  useEffect(() => {
    if (!fullscreen) return undefined;
    const onKey = (e) => e.key === "Escape" && setFullscreen(false);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [fullscreen]);

  const saveMutation = useMutation({
    mutationFn: () => {
      const all = parts.flatMap((p) => p.operations);
      const send = isNew
        ? (body) => api.post("/line-planner/erp/bulletin/", body)
        : (body) => api.put(`/line-planner/erp/bulletin/${obmId}/`, body);
      return send({
          master: {
            ...master,
            total_aml: sum(all, "aml").toFixed(2),
            total_op: sum(all, "op").toFixed(2),
            total_hp: sum(all, "hp").toFixed(2),
          },
          parts: parts.map((p) => ({ part_id: p.part_id, operations: p.operations })),
          removed_ids: removedIds,
        })
        .then((r) => r.data);
    },
    onSuccess: (data) => {
      qc.setQueryData(["lp-bulletin", String(data.master.id)], data);
      qc.invalidateQueries({ queryKey: ["lp-erp-styles"] });
      toast.success(isNew ? "Operation bulletin saved" : "Operation bulletin updated");
      // the saved line layout of this style follows the Layout IDs
      const sync = data.layout_sync?.[0];
      if (sync) {
        const lost = sync.dropped?.length ? ` · ${sync.dropped.length} IoT device${sync.dropped.length === 1 ? "" : "s"} left without a station` : "";
        toast(`Line layout now follows the bulletin · ${sync.stations} stations${lost}`, { icon: "🔄", duration: 6000 });
      }
      setDirty(false);
      onSaved?.(data.master);
    },
    onError: (err) => {
      if (err?.response?.status === 403) return; // api.js already explained it
      toast.error(err?.response?.data?.detail || (isNew ? "Save failed" : "Update failed"));
    },
  });

  /** "Employee ID" heading: set a person of the line on each row that has
   *  none — the best-skilled by the skill matrix first, then the rest of the
   *  line by priority (equal fits are settled by chance). The rows stay
   *  editable, and nothing is stored until Save / Update. */
  const skillMutation = useMutation({
    mutationFn: () =>
      api
        .post("/line-planner/erp/bulletin-skilled-employees/", {
          line_id: master.line_id,
          rows: parts.flatMap((p) =>
            p.operations.map((o) => ({
              key: o._key,
              operation_id: o.operation_id,
              operation_name: o.operation_name,
              machine_name: o.machine_name,
              layout_id: o.layout_id,
              employee_id: o.employee_id,
            }))
          ),
        })
        .then((r) => r.data),
    onSuccess: (data) => {
      const picked = new Map((data.picks || []).map((p) => [p.key, p]));
      if (picked.size) {
        apply(
          master,
          parts.map((p) => ({
            ...p,
            operations: p.operations.map((o) => {
              const hit = picked.get(o._key);
              return hit ? { ...o, employee_id: hit.employee_id, employee_name: hit.employee_name || "" } : o;
            }),
          }))
        );
      }
      const by = data.by_basis || {};
      const notes = [
        by.exact ? `${by.exact} by their skill` : "",
        by.similar ? `${by.similar} by a similar skill` : "",
        by.machine ? `${by.machine} by machine` : "",
        by.list ? `${by.list} from the line's list` : "",
        data.kept ? `${data.kept} kept` : "",
        data.unfilled ? `${data.unfilled} left empty — the line has ${data.line_people} active employees` : "",
      ].filter(Boolean);
      if (picked.size) toast.success(`${picked.size} set · ${notes.join(" · ")}`, { duration: 9000 });
      else if (!data.line_people) toast.error("No active employee is on this line in HR.", { duration: 7000 });
      else toast(notes.join(" · ") || "Every row already has an employee.", { icon: "ℹ️", duration: 7000 });
    },
    onError: (err) => toast.error(err?.response?.data?.detail || "Could not read the skill matrix"),
  });

  // ---------------------------------------------------------- state helpers
  /** Apply an edit. recalc = run Confirm SMV (as the ERP does by itself when
   *  SMV, manpower, hours, efficiency or the operation list change). */
  function apply(nextMaster, nextParts, { recalc = false, heads = recalc } = {}) {
    let m = nextMaster;
    let p = withSerial(nextParts);
    if (recalc && p.some((x) => x.operations.length)) [m, p] = confirmSmv(m, p, manual);
    // operator / helper head-counts move only with manpower, HP or the row list,
    // so a remark or layout edit leaves the stored figures alone
    setMaster(heads ? withHeads(m, p) : m);
    setParts(p);
    setDirty(true);
  }

  const setField = (key, recalc) => (e) =>
    apply({ ...master, [key]: e.target.value }, parts, { recalc, heads: key === "total_manpower" });

  /** Edit one row: a field and its value, or an object of several fields. */
  function setOp(pi, key, opKey, value) {
    const patch = typeof opKey === "object" ? opKey : { [opKey]: value };
    apply(
      master,
      parts.map((p, i) =>
        i !== pi
          ? p
          : { ...p, operations: p.operations.map((o) => (o._key === key ? { ...o, ...patch } : o)) }
      ),
      // a typed SMV moves the totals, pitch, targets, TML and AML, as Confirm SMV does
      { recalc: "smv" in patch, heads: "hp" in patch }
    );
  }

  function dropIds(ops) {
    const ids = ops.map((o) => o.id).filter(Boolean);
    if (ids.length) setRemovedIds((r) => [...r, ...ids]);
  }

  function removeOperation(pi, op) {
    setConfirm({
      title: "Remove operation?",
      text: `${op.operation_name || "This operation"} will be removed from the ERP operation bulletin when you press Update.`,
      run: () => {
        dropIds([op]);
        apply(
          master,
          parts.map((p, i) =>
            i !== pi ? p : { ...p, operations: p.operations.filter((o) => o._key !== op._key) }
          ),
          { recalc: true }
        );
      },
    });
  }

  function removePart(pi) {
    const part = parts[pi];
    const n = part.operations.length;
    setConfirm({
      title: "Remove part?",
      text: `${part.part_name || "This part"} and its ${n} operation${n === 1 ? "" : "s"} will be removed from the ERP operation bulletin when you press Update.`,
      run: () => {
        dropIds(part.operations);
        apply(master, parts.filter((_, i) => i !== pi), { recalc: true });
      },
    });
  }

  function duplicateOperation(pi, op) {
    const copy = { ...op, _key: newKey() };
    delete copy.id;
    apply(
      master,
      parts.map((p, i) => {
        if (i !== pi) return p;
        const at = p.operations.findIndex((o) => o._key === op._key);
        const ops = p.operations.slice();
        ops.splice(at + 1, 0, copy);
        return { ...p, operations: ops };
      }),
      { recalc: true }
    );
  }

  function addPart(partId) {
    setPartPick("");
    if (!partId) return;
    if (parts.some((p) => String(p.part_id) === String(partId))) {
      toast.error("This part already exists!");
      return;
    }
    const def = (attrs.parts || []).find((p) => String(p.id) === String(partId));
    if (!def) return;
    const next = [...parts, { part_id: def.id, part_name: def.name, operations: [] }];
    setParts(next);
    setPicker(next.length - 1);
  }

  function addOperations(pi, picked) {
    const fresh = picked.map((o) => ({
      oc_id: o.oc_id,
      part_id: parts[pi].part_id,
      operation_id: o.operation_id,
      operation_name: o.operation_name,
      mc_id: o.mc_id,
      machine_name: o.machine_name,
      smv: num(o.smv).toFixed(2),
      tgt_per_hr: num(o.tgt_per_hr).toFixed(2),
      tml: "",
      aml: "",
      op: "",
      hp: "",
      layout_id: null,
      employee_id: null,
      employee_name: "",
      pf_id: o.pf_id ?? null,
      folder_id: o.folder_id ?? null,
      guide_id: o.guide_id ?? null,
      remarks: "",
      _key: newKey(),
    }));
    apply(
      master,
      parts.map((p, i) => (i !== pi ? p : { ...p, operations: [...p.operations, ...fresh] })),
      { recalc: true }
    );
    setPicker(null);
  }

  // ---------------------------------------------------------- derived views
  const allOps = useMemo(() => parts.flatMap((p) => p.operations), [parts]);
  const machineList = useMemo(() => {
    const seen = new Map();
    allOps.forEach((o) => seen.has(o.mc_id) || seen.set(o.mc_id, o.machine_name));
    return [...seen].map(([id, name]) => ({ id, name }));
  }, [allOps]);

  const hasFilter = Object.values(filter).some(Boolean);
  const visibleParts = useMemo(() => {
    const q = filter.operation_name.trim().toLowerCase();
    return parts
      .map((p, index) => ({
        ...p,
        index,
        operations: !hasFilter
          ? p.operations
          : p.operations.filter(
              (o) =>
                (!q || String(o.operation_name || "").toLowerCase().includes(q)) &&
                (!filter.mc_id || String(o.mc_id) === filter.mc_id) &&
                (!filter.pf_id || String(o.pf_id) === filter.pf_id) &&
                (!filter.folder_id || String(o.folder_id) === filter.folder_id) &&
                (!filter.guide_id || String(o.guide_id) === filter.guide_id)
            ),
      }))
      .filter((p) => !hasFilter || p.operations.length > 0);
  }, [parts, filter, hasFilter]);
  const visibleOps = visibleParts.flatMap((p) => p.operations);

  const machineSummary = useMemo(() => machineRequirement(allOps, manual), [allOps, manual]);

  // Enter / ↓ / ↑ walk down and up a column, as in the ERP grid
  function onNavKey(e, col, sl) {
    const step = e.key === "Enter" || e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    tableRef.current?.querySelector(`[data-nav="${col}-${sl + step}"]`)?.focus();
  }

  function goBack() {
    if (!dirty) return onBack?.();
    return setConfirm({
      title: "Discard changes?",
      text: "This bulletin has changes that are not saved yet.",
      action: "Discard",
      run: () => onBack?.(),
    });
  }

  // new bulletin: the three pick fields the ERP locks once it is saved
  async function pickStyle(style) {
    apply({ ...master, style_id: style.stl_id, style_name: style.stl_no }, parts);
    try {
      const { data } = await api.get("/line-planner/erp/bulletin-styles/", { params: { style_id: style.stl_id } });
      setMaster((m) => (m && m.style_id === style.stl_id ? { ...m, order_qty: data.qty } : m));
    } catch {
      /* order qty stays for the user to type */
    }
  }
  const canSave = isNew
    ? !!(master?.buyer_id && master?.style_id && master?.line_id) && allOps.length > 0
    : dirty && allOps.length > 0;

  const headerBar = (
    <div className="flex flex-col gap-2 bg-gradient-to-r from-teal-600 to-cyan-600 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex items-center gap-2 text-base font-bold tracking-wide text-white">
        {onBack ? (
          <button type="button" onClick={goBack} title="Back to the list" className="rounded-md border border-white/60 p-1 hover:bg-white/10">
            <ChevronLeft className="h-4 w-4" />
          </button>
        ) : null}
        <ClipboardList className="h-5 w-5" /> {isCopy ? "Copy" : isNew ? "Add" : "Edit"} Operation Breakdown
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-cyan-50">
        {master && !isNew ? (
          <span>
            {master.style_name} · {master.hr_line_name} · {allOps.length} operations
          </span>
        ) : null}
        {dirty ? (
          <span className="rounded bg-amber-300 px-2 py-0.5 font-semibold text-amber-900">Unsaved changes</span>
        ) : null}
        {!readOnly ? (
          <button
            type="button"
            disabled={!canSave || saveMutation.isPending}
            onClick={() => saveMutation.mutate()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-teal-700 shadow hover:bg-teal-50 disabled:opacity-60"
            title="Save to the ERP operation breakdown"
          >
            <Save className="h-4 w-4" />{" "}
            {saveMutation.isPending ? "Saving…" : isNew ? "Save" : "Update"}
          </button>
        ) : null}
      </div>
    </div>
  );

  if ((sourceId && bulletinQ.isLoading) || !master) {
    return (
      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
        {headerBar}
        <div className="px-4 py-8 text-center text-sm text-slate-500">
          {bulletinQ.isError ? "Could not load the operation bulletin." : "Loading operation bulletin…"}
        </div>
      </div>
    );
  }

  const hrs = show(master.planed_working_hour);
  const eff = show(master.efficiency);

  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
      {headerBar}

      <div className="space-y-3 p-3">
          {isCopy ? (
            <p className="flex flex-wrap items-center gap-x-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
              <Copy className="h-4 w-4 shrink-0" />
              <span>
                Copy of <b>{bulletinQ.data?.master?.style_name}</b> · {bulletinQ.data?.master?.line_name}.
              </span>
              <span>
                {master.style_id
                  ? "Change anything you need, then press Save to create the new bulletin."
                  : "Choose the style this copy is for, then change anything you need and press Save."}
              </span>
            </p>
          ) : null}
          {/* the master figures, kept slim so the operations below have the screen */}
          <div className="rounded-xl border border-slate-200 bg-white">
            {isNew ? (
              <div className="grid grid-cols-2 gap-x-3 gap-y-2 border-b border-slate-100 bg-slate-50/70 px-3 py-2 lg:grid-cols-[1fr_1.4fr_2.8fr_1.3fr]">
                <Info label="Unit" value={master.unit_name} stacked />
                <Pick label="Buyer">
                  <select
                    value={master.buyer_id}
                    onChange={(e) => apply({ ...master, buyer_id: e.target.value, style_id: "", style_name: "" }, parts)}
                    className={pickCls}
                  >
                    <option value="">Select Buyer Name</option>
                    {(attrs.buyers || []).map((b) => <option key={b.b_id} value={b.b_id}>{b.b_name}</option>)}
                  </select>
                </Pick>
                <Pick label="Style" className="col-span-2 lg:col-span-1">
                  <StylePicker buyerId={master.buyer_id} value={master.style_name} onPick={pickStyle} />
                </Pick>
                <Pick label="Line No" className="col-span-2 lg:col-span-1">
                  <select value={master.line_id} onChange={(e) => apply({ ...master, line_id: e.target.value }, parts)} className={pickCls}>
                    <option value="">Select Line Name</option>
                    {(attrs.lines || []).map((l) => <option key={l.line_id} value={l.line_id}>{l.line_name}</option>)}
                  </select>
                </Pick>
              </div>
            ) : (
              <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1 border-b border-slate-100 bg-slate-50/70 px-3 py-1.5">
                <Info label="Unit" value={master.unit_name} />
                <Info label="Buyer" value={master.buyer_name} />
                <Info label="Style" value={master.style_name} />
                <Info label="Line" value={master.line_name} />
              </div>
            )}

            <div className="flex flex-wrap items-end gap-x-4 gap-y-2 px-3 py-2">
              {/* typed in */}
              <div className="flex flex-wrap items-end gap-2">
                <Cell label="Order Qty" value={master.order_qty} onChange={setField("order_qty")} disabled={readOnly} />
                <Cell label="Work Hr" title="Planed Working Hr" value={master.planed_working_hour} onChange={setField("planed_working_hour", true)} disabled={readOnly} />
                <Cell label="Eff. %" title="Efficiency %" value={master.efficiency} onChange={setField("efficiency", true)} disabled={readOnly} />
                <Cell label="Manpower" title="Total Manpower" value={master.total_manpower} onChange={setField("total_manpower", true)} disabled={readOnly} />
                <Cell label="Plan Target" value={master.planed_target} onChange={setField("planed_target")} disabled={readOnly} />
              </div>
              {/* follows from the operations */}
              <div className="grid min-w-0 flex-1 basis-[420px] grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-1.5 border-slate-200 lg:border-l lg:pl-4">
                <Stat label="Operators" title="No Of Operator (Planed)" value={master.no_of_operator} />
                <Stat label="Helpers" title="No Of Helper (Planed)" value={master.no_of_helper} />
                <Stat label="Pitch" title="Pitch Time" value={master.pitch_time} />
                <Stat label="M/C SMV" title="Machine SMV" value={master.machine_smv} />
                <Stat label="Manual SMV" value={master.manual_smv} />
                <Stat label="Total SMV" value={master.total_smv} strong />
                <Stat label={`100% · ${hrs}h`} title={`Target 100% Efficiency (${hrs} Hrs)`} value={master.target_hndrd_eff_ten_hrs} />
                <Stat label={`${eff}% · ${hrs}h`} title={`Target ${eff}% Efficiency (${hrs} Hrs)`} value={master.target_given_eff_ten_hrs} />
                <Stat label={`${eff}% · 1h`} title={`Target ${eff}% Efficiency (01 Hrs)`} value={master.target_given_eff_one_hrs} strong />
              </div>
            </div>
          </div>

          <div className={fullscreen ? "fixed inset-0 z-50 flex flex-col gap-2 bg-white p-3" : "space-y-2"}>
            {/* part picker + actions */}
            <div className="flex flex-wrap items-center gap-2">
              {!readOnly ? (
                <select
                  value={partPick}
                  onChange={(e) => addPart(e.target.value)}
                  className="w-56 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-700 focus:border-teal-400 focus:outline-none"
                >
                  <option value="">Select Part Name</option>
                  {(attrs.parts || []).map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              ) : null}
              <div className="ml-auto flex items-center gap-2">
                {!readOnly ? (
                  <button
                    type="button"
                    onClick={() => apply(master, parts, { recalc: true, heads: false })}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-teal-700"
                  >
                    <CheckCircle2 className="h-4 w-4" /> Confirm SMV
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => setFullscreen((f) => !f)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-teal-600 px-3 py-1.5 text-sm font-semibold text-teal-700 hover:bg-teal-50"
                >
                  {fullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
                  {fullscreen ? "Exit full screen" : "Full screen"}
                </button>
              </div>
            </div>

            {/* operations table */}
            <div
              ref={tableRef}
              className={`overflow-auto rounded-xl border border-slate-200 ${fullscreen ? "min-h-0 flex-1" : "max-h-[max(420px,calc(100vh-300px))]"}`}
            >
              <table className="w-full border-separate border-spacing-0 text-[13px]">
                <thead className="sticky top-0 z-20">
                  <tr className="bg-teal-600 text-center text-white">
                    {COLUMNS.map((c) => (
                      <th key={c} className={`whitespace-nowrap px-2 py-2 font-semibold ${c === "Operation" ? "text-left" : ""}`}>
                        {c === "Employee ID" && !readOnly ? (
                          <button
                            type="button"
                            disabled={skillMutation.isPending || !allOps.length}
                            onClick={() => (master.line_id ? skillMutation.mutate() : toast.error("Select the line first."))}
                            title="Set an employee of this line on every row that has none: the best-skilled by the skill matrix first, then the rest of the line. You can still change any row."
                            className="inline-flex items-center gap-1 rounded-md border border-white/60 px-2 py-0.5 font-semibold hover:bg-white/15 disabled:opacity-60"
                          >
                            <UserCheck className="h-3.5 w-3.5" />
                            {skillMutation.isPending ? "Checking skill…" : c}
                          </button>
                        ) : c}
                      </th>
                    ))}
                    <th className="sticky right-0 bg-teal-600 px-2 py-2 font-semibold">Actions</th>
                  </tr>
                  <tr className="bg-white">
                    <td className={filterTd} />
                    <td className={filterTd}>
                      <div className="relative">
                        <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                        <input
                          type="text"
                          value={filter.operation_name}
                          onChange={(e) => setFilter((f) => ({ ...f, operation_name: e.target.value }))}
                          placeholder="Search Operation..."
                          className="w-full min-w-[170px] rounded-md border border-slate-200 py-1 pl-7 pr-2 text-xs focus:border-teal-400 focus:outline-none"
                        />
                      </div>
                    </td>
                    <td className={filterTd}>
                      <FilterSelect value={filter.mc_id} options={machineList} onChange={(v) => setFilter((f) => ({ ...f, mc_id: v }))} />
                    </td>
                    <td className={filterTd} colSpan={8} />
                    <td className={filterTd}>
                      <FilterSelect value={filter.pf_id} options={attrs.pressure_foots} onChange={(v) => setFilter((f) => ({ ...f, pf_id: v }))} />
                    </td>
                    <td className={filterTd}>
                      <FilterSelect value={filter.folder_id} options={attrs.folders} onChange={(v) => setFilter((f) => ({ ...f, folder_id: v }))} />
                    </td>
                    <td className={filterTd}>
                      <FilterSelect value={filter.guide_id} options={attrs.guides} onChange={(v) => setFilter((f) => ({ ...f, guide_id: v }))} />
                    </td>
                    <td className={filterTd} />
                    <td className={`${filterTd} sticky right-0 bg-white text-center`}>
                      <button
                        type="button"
                        title="Reset Filter"
                        onClick={() => setFilter(EMPTY_FILTER)}
                        className="rounded-md border border-teal-500 p-1.5 text-teal-600 hover:bg-teal-50"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                </thead>
                <tbody>
                  {visibleParts.length === 0 ? (
                    <tr>
                      <td colSpan={COLUMNS.length + 1} className="px-3 py-8 text-center text-sm text-slate-400">
                        {hasFilter ? "No operation matches the filter." : "No operations yet — select a part name to add operations."}
                      </td>
                    </tr>
                  ) : null}
                  {visibleParts.map((part) => (
                    <PartRows
                      key={part.part_id}
                      part={part}
                      collapsed={!!collapsed[part.part_id]}
                      onToggle={() => setCollapsed((c) => ({ ...c, [part.part_id]: !c[part.part_id] }))}
                      readOnly={readOnly}
                      attrs={attrs}
                      lineId={master.line_id}
                      onPick={() => setPicker(part.index)}
                      onRemovePart={() => removePart(part.index)}
                      onSetOp={(key, k, v) => setOp(part.index, key, k, v)}
                      onDuplicate={(op) => duplicateOperation(part.index, op)}
                      onRemove={(op) => removeOperation(part.index, op)}
                      onNavKey={onNavKey}
                    />
                  ))}
                </tbody>
                {visibleOps.length ? (
                  <tfoot className="sticky bottom-0 z-10">
                    <tr className="bg-slate-100 font-bold text-slate-800">
                      <td colSpan={3} className="border-t border-slate-300 px-2 py-1.5">Total</td>
                      <td className={totalTd}>{sum(visibleOps, "smv").toFixed(2)}</td>
                      <td className={totalTd} />
                      <td className={totalTd}>{sum(visibleOps, "tml").toFixed(2)}</td>
                      <td className={totalTd}>{sum(visibleOps, "aml").toFixed(2)}</td>
                      <td className={totalTd}>{sum(visibleOps, "op").toFixed(2)}</td>
                      <td className={totalTd}>{sum(visibleOps, "hp").toFixed(2)}</td>
                      <td colSpan={7} className="border-t border-slate-300" />
                    </tr>
                  </tfoot>
                ) : null}
              </table>
            </div>
          </div>

          {/* machine requirement */}
          {machineSummary.rows > 0 ? (
            <table className="border-collapse text-xs">
              <thead>
                <tr>
                  <th colSpan={6} className="border border-slate-300 bg-slate-50 px-3 py-1.5 text-center font-bold">
                    MACHINE REQUIREMENT
                  </th>
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: machineSummary.rows }, (_, r) => (
                  <tr key={r}>
                    {machineSummary.cols.map((col, c) => [
                      <td key={`n${c}`} className="border border-slate-300 px-3 py-1">{col[r]?.name || ""}</td>,
                      <td key={`t${c}`} className="border border-slate-300 px-3 py-1 text-center tabular-nums">{col[r]?.total ?? ""}</td>,
                    ])}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="font-bold">
                  <td colSpan={2} className="border border-slate-300 px-3 py-1 text-center">Total Op/Hp</td>
                  <td className="border border-slate-300 px-3 py-1 text-center tabular-nums">{machineSummary.opTotal}</td>
                  <td className="border border-slate-300 px-3 py-1 text-center tabular-nums">{machineSummary.hpTotal}</td>
                  <td colSpan={2} className="border border-slate-300 px-3 py-1 text-center tabular-nums">
                    {machineSummary.opTotal + machineSummary.hpTotal}
                  </td>
                </tr>
              </tfoot>
            </table>
          ) : null}
      </div>

      {picker !== null && parts[picker] ? (
        <OperationPicker
          part={parts[picker]}
          onClose={() => setPicker(null)}
          onConfirm={(picked) => addOperations(picker, picked)}
        />
      ) : null}

      {confirm ? (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-900/40 p-4" onClick={() => setConfirm(null)}>
          <div className="w-full max-w-sm rounded-2xl bg-white p-5 text-center shadow-xl" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <div className="mx-auto mb-2 flex h-10 w-10 items-center justify-center rounded-full bg-rose-100 text-rose-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div className="text-base font-semibold text-slate-900">{confirm.title}</div>
            <div className="mt-1 text-sm text-slate-600">{confirm.text}</div>
            <div className="mt-4 flex justify-center gap-2">
              <button type="button" onClick={() => setConfirm(null)} className="rounded-lg border border-slate-300 px-4 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50">
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const run = confirm.run;
                  setConfirm(null);
                  run();
                }}
                className="rounded-lg bg-rose-600 px-4 py-1.5 text-sm font-semibold text-white hover:bg-rose-700"
              >
                {confirm.action || "Yes, Remove"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

const COPIED_FIGURES = [
  "efficiency", "planed_working_hour", "total_manpower", "planed_target",
  "target_hndrd_eff_ten_hrs", "target_given_eff_ten_hrs", "target_given_eff_one_hrs",
  "no_of_operator", "no_of_helper", "machine_smv", "manual_smv", "total_smv", "pitch_time",
];
const EMPTY_FILTER = { operation_name: "", mc_id: "", pf_id: "", folder_id: "", guide_id: "" };
const COLUMNS = [
  "#", "Operation", "MC", "S.M.V", "TGT./HR.", "TML", "AML", "OP", "HP",
  "Layout ID", "Employee ID", "Pressure Foots", "Folder", "Attachment & Gauge", "Remarks",
];
const filterTd = "border-b border-slate-200 px-1.5 py-1.5";
const totalTd = "border-t border-slate-300 px-2 py-1.5 text-center tabular-nums";
const td = "border-b border-slate-100 px-1.5 py-1";
const numInput =
  "w-[72px] rounded-md border border-slate-200 px-1.5 py-1 text-center text-[13px] tabular-nums focus:border-teal-400 focus:outline-none disabled:bg-slate-50";
const roInput = `${numInput} bg-slate-100 text-slate-600`;
const rowSelect =
  "w-full min-w-[120px] rounded-md border border-slate-200 bg-white px-1.5 py-1 text-[13px] text-slate-700 focus:border-teal-400 focus:outline-none disabled:bg-slate-50";

/** A typed SMV and the hourly target that follows from it (60 ÷ SMV). */
function smvPatch(text) {
  const smv = num(text);
  return { smv: text, tgt_per_hr: smv > 0 ? String(Math.round(60 / smv)) : "" };
}

function PartRows({
  part, collapsed, onToggle, readOnly, attrs, lineId,
  onPick, onRemovePart, onSetOp, onDuplicate, onRemove, onNavKey,
}) {
  return (
    <>
      <tr className="bg-teal-50">
        <td colSpan={COLUMNS.length + 1} className="border-b border-teal-100 px-2 py-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={onToggle} title={collapsed ? "Expand" : "Collapse"} className="text-teal-700">
              <ChevronDown className={`h-4 w-4 transition-transform ${collapsed ? "-rotate-90" : ""}`} />
            </button>
            <FolderOpen className="h-4 w-4 text-teal-600" />
            <span className="text-sm font-bold uppercase tracking-wide text-teal-800">{part.part_name}</span>
            <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-teal-600 px-1.5 text-[11px] font-bold text-white">
              {part.operations.length}
            </span>
            {!readOnly ? (
              <>
                <button type="button" onClick={onPick} title="Pick operations" className="inline-flex items-center gap-1 rounded-md border border-teal-500 bg-white px-2.5 py-1 text-xs font-semibold text-teal-700 hover:bg-teal-50">
                  <ListPlus className="h-3.5 w-3.5" /> Add Operations
                </button>
                <button type="button" onClick={onRemovePart} className="inline-flex items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-semibold text-rose-600 hover:bg-rose-50">
                  <Trash2 className="h-3.5 w-3.5" /> Remove Part
                </button>
              </>
            ) : null}
          </div>
        </td>
      </tr>
      {collapsed
        ? null
        : part.operations.map((op) => {
            const edit = (k) => (e) => onSetOp(op._key, k, e.target.value);
            const nav = (col) => ({
              "data-nav": `${col}-${op.sl}`,
              onKeyDown: (e) => onNavKey(e, col, op.sl),
            });
            return (
              <tr key={op._key} className="hover:bg-slate-50">
                <td className={`${td} text-center text-slate-500`}>{op.sl}</td>
                <td className={`${td} whitespace-nowrap text-slate-800`}>
                  {op.operation_name}
                  {!op.id ? <span className="ml-1.5 rounded bg-emerald-100 px-1 text-[10px] font-semibold text-emerald-700">new</span> : null}
                </td>
                <td className={`${td} whitespace-nowrap text-slate-700`}>{op.machine_name}</td>
                <td className={td}>
                  <input
                    type="text"
                    inputMode="decimal"
                    disabled={readOnly}
                    value={show(op.smv)}
                    onChange={(e) => onSetOp(op._key, smvPatch(e.target.value))}
                    title="SMV of this operation in this bulletin"
                    className={numInput}
                    {...nav("smv")}
                  />
                </td>
                <td className={td}><input type="text" readOnly value={show(op.tgt_per_hr)} className={roInput} {...nav("tgt")} /></td>
                <td className={td}><input type="text" readOnly value={show(op.tml)} className={roInput} {...nav("tml")} /></td>
                <td className={td}><input type="text" inputMode="decimal" disabled={readOnly} value={show(op.aml)} onChange={edit("aml")} className={numInput} {...nav("aml")} /></td>
                <td className={td}><input type="text" inputMode="decimal" disabled={readOnly} value={show(op.op)} onChange={edit("op")} className={numInput} {...nav("op")} /></td>
                <td className={td}><input type="text" inputMode="decimal" disabled={readOnly} value={show(op.hp)} onChange={edit("hp")} className={numInput} {...nav("hp")} /></td>
                <td className={td}>
                  <select disabled={readOnly} value={show(op.layout_id)} onChange={edit("layout_id")} className={`${rowSelect} !min-w-[92px]`}>
                    <option value="">Layout ID</option>
                    {(attrs.layout_ids || []).map((n) => <option key={n} value={n}>{n}</option>)}
                  </select>
                </td>
                <td className={td}>
                  <EmployeePicker
                    disabled={readOnly}
                    lineId={lineId}
                    value={op.employee_id}
                    name={op.employee_name}
                    onPick={(e) => onSetOp(op._key, { employee_id: e?.employee_id || null, employee_name: e?.employee_name || "" })}
                  />
                </td>
                <td className={td}><RowSelect disabled={readOnly} value={op.pf_id} options={attrs.pressure_foots} placeholder="Choose Pressure Foot ..." onChange={edit("pf_id")} /></td>
                <td className={td}><RowSelect disabled={readOnly} value={op.folder_id} options={attrs.folders} placeholder="Choose Folder ..." onChange={edit("folder_id")} /></td>
                <td className={td}><RowSelect disabled={readOnly} value={op.guide_id} options={attrs.guides} placeholder="Choose Guide ..." onChange={edit("guide_id")} /></td>
                <td className={td}>
                  <input type="text" disabled={readOnly} value={show(op.remarks)} onChange={edit("remarks")} maxLength={191} className="w-[110px] rounded-md border border-slate-200 px-1.5 py-1 text-[13px] focus:border-teal-400 focus:outline-none disabled:bg-slate-50" {...nav("remarks")} />
                </td>
                <td className={`${td} sticky right-0 whitespace-nowrap bg-white text-center`}>
                  {!readOnly ? (
                    <>
                      <button type="button" title="Duplicate row" onClick={() => onDuplicate(op)} className="mr-1 rounded-md border border-sky-200 p-1.5 text-sky-600 hover:bg-sky-50">
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                      <button type="button" title="Remove" onClick={() => onRemove(op)} className="rounded-md border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50">
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </>
                  ) : null}
                </td>
              </tr>
            );
          })}
    </>
  );
}

/** Type-to-search employee of the active unit (HR list); the row keeps the
 *  employee's ID. The list opens over the table, so the grid's own scrolling
 *  does not cut it off. */
function EmployeePicker({ value, name, lineId, disabled, onPick }) {
  const [text, setText] = useState("");
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [box, setBox] = useState(null);
  const inputRef = useRef(null);
  const unitId = useAuthStore((s) => s.unitId);

  useEffect(() => {
    const t = setTimeout(() => setTerm(text.trim()), 300);
    return () => clearTimeout(t);
  }, [text]);

  const q = useQuery({
    queryKey: ["lp-bulletin-employees", String(unitId), String(lineId || ""), term],
    queryFn: () =>
      api
        .get("/line-planner/erp/bulletin-employees/", { params: { search: term, line_id: lineId || undefined } })
        .then((r) => r.data),
    enabled: open,
    staleTime: 60 * 1000,
  });
  const list = q.data || [];
  useEffect(() => setActive(0), [q.data]);

  // keep the list under (or, near the bottom of the screen, above) the input
  useLayoutEffect(() => {
    if (!open) return undefined;
    const place = () => {
      const r = inputRef.current?.getBoundingClientRect();
      if (!r) return;
      const below = window.innerHeight - r.bottom;
      const up = below < 230 && r.top > below;
      setBox({
        left: Math.max(8, Math.min(r.left, window.innerWidth - 328)),
        ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
        maxHeight: Math.max(120, Math.min(260, (up ? r.top : below) - 12)),
      });
    };
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open]);

  const close = () => {
    setOpen(false);
    setText("");
  };
  const pick = (e) => {
    onPick(e);
    close();
    inputRef.current?.blur();
  };
  function onKeyDown(e) {
    if (e.key === "Escape") return inputRef.current?.blur();
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      return setActive((a) => Math.max(0, Math.min(list.length - 1, a + step)));
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (list[active]) pick(list[active]);
    }
    return undefined;
  }

  return (
    <div className="relative w-[150px]">
      <input
        ref={inputRef}
        type="text"
        autoComplete="off"
        disabled={disabled}
        value={open ? text : show(value)}
        title={value ? `${value}${name ? ` — ${name}` : ""}` : ""}
        placeholder={open && value ? String(value) : "Search employee"}
        onFocus={() => setOpen(true)}
        onBlur={close}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        className={`w-full rounded-md border border-slate-200 bg-white py-1 pl-1.5 text-[13px] text-slate-700 focus:border-teal-400 focus:outline-none disabled:bg-slate-50 ${value && !disabled ? "pr-6" : "pr-1.5"}`}
      />
      {value && !disabled && !open ? (
        <button type="button" title="Clear employee" onClick={() => onPick(null)} className="absolute right-1 top-[5px] rounded p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600">
          <X className="h-3.5 w-3.5" />
        </button>
      ) : null}
      {value && name ? <div className="truncate px-0.5 pt-0.5 text-[11px] leading-tight text-slate-500" title={name}>{name}</div> : null}
      {open && box
        ? createPortal(
            <ul
              style={box}
              onMouseDown={(e) => e.preventDefault()}
              className="fixed z-[80] w-80 overflow-auto rounded-lg border border-slate-200 bg-white py-1 text-[13px] shadow-xl"
            >
              {q.isLoading ? <li className="px-3 py-1.5 text-slate-400">Searching…</li> : null}
              {q.isError ? <li className="px-3 py-1.5 text-rose-600">Could not load employees</li> : null}
              {list.map((e, i) => (
                <li key={e.employee_id}>
                  <button
                    type="button"
                    onMouseEnter={() => setActive(i)}
                    onClick={() => pick(e)}
                    className={`block w-full px-3 py-1.5 text-left ${i === active ? "bg-teal-50" : ""} ${String(e.employee_id) === String(value) ? "font-semibold text-teal-700" : "text-slate-800"}`}
                  >
                    <span className="tabular-nums">{e.employee_id}</span> — {e.employee_name}
                    <small className="block text-[11px] font-normal text-slate-400">
                      {[e.designation, e.line_name].filter(Boolean).join(" · ")}
                    </small>
                  </button>
                </li>
              ))}
              {!q.isLoading && !q.isError && !list.length ? (
                <li className="px-3 py-1.5 text-slate-400">No employee found</li>
              ) : null}
            </ul>,
            document.body
          )
        : null}
    </div>
  );
}

function RowSelect({ value, options, placeholder, onChange, disabled }) {
  return (
    <select disabled={disabled} value={show(value)} onChange={onChange} className={rowSelect}>
      <option value="">{placeholder}</option>
      {(options || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
    </select>
  );
}

function FilterSelect({ value, options, onChange }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className="w-full min-w-[100px] rounded-md border border-slate-200 bg-white px-1.5 py-1 text-xs text-slate-600 focus:border-teal-400 focus:outline-none">
      <option value="">Select</option>
      {(options || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
    </select>
  );
}

const fieldLabel = "text-[10px] font-semibold uppercase tracking-wide text-slate-500";

/** A fact of the bulletin that is not edited here (unit, buyer, style, line). */
function Info({ label, value, stacked }) {
  if (stacked) {
    return (
      <div className="flex min-w-0 flex-col gap-1">
        <span className={fieldLabel}>{label}</span>
        <span className="flex h-8 items-center truncate text-sm font-semibold text-slate-900">{value || "—"}</span>
      </div>
    );
  }
  return (
    <span className="min-w-0 text-sm" title={value || ""}>
      <span className={`mr-1.5 ${fieldLabel}`}>{label}</span>
      <span className="font-semibold text-slate-900">{value || "—"}</span>
    </span>
  );
}

const pickCls =
  "h-8 w-full rounded-lg border border-slate-300 bg-white px-2.5 text-sm text-slate-900 focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-100";

function Pick({ label, className = "", children }) {
  return (
    <div className={`flex min-w-0 flex-col gap-1 ${className}`}>
      <span className={fieldLabel}>{label}</span>
      {children}
    </div>
  );
}

/** A figure that follows from the operations — shown, never typed. */
function Stat({ label, title, value, strong }) {
  const text = show(value);
  return (
    <div
      className={`min-w-0 rounded-lg border px-2 py-1 ${strong ? "border-teal-200 bg-teal-50" : "border-slate-200 bg-slate-50"}`}
      title={title || label}
    >
      <div className="truncate text-[10px] font-medium leading-4 text-slate-500">{label}</div>
      <div className={`truncate text-sm font-bold leading-5 tabular-nums ${strong ? "text-teal-800" : "text-slate-800"}`}>
        {text === "" ? "—" : text}
      </div>
    </div>
  );
}

/** Type-to-search style list of the chosen buyer (new bulletin). */
function StylePicker({ buyerId, value, onPick }) {
  const [text, setText] = useState("");
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setTerm(text.trim()), 400);
    return () => clearTimeout(t);
  }, [text]);
  useEffect(() => setText(""), [buyerId]);
  const q = useQuery({
    queryKey: ["lp-bulletin-styles", String(buyerId), term],
    queryFn: () =>
      api.get("/line-planner/erp/bulletin-styles/", { params: { buyer_id: buyerId, search: term } }).then((r) => r.data),
    enabled: !!buyerId && open,
  });
  return (
    <div className="relative">
      <input
        type="text"
        disabled={!buyerId}
        value={open ? text : value || ""}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onChange={(e) => setText(e.target.value)}
        placeholder={buyerId ? "Search Style Name" : "Select a buyer first"}
        className={`${pickCls} disabled:bg-slate-100`}
      />
      {open && buyerId ? (
        <ul className="absolute left-0 right-0 top-full z-30 mt-1 max-h-60 overflow-auto rounded-lg border border-slate-200 bg-white py-1 text-sm shadow-lg">
          {q.isLoading ? <li className="px-3 py-1.5 text-slate-400">Searching…</li> : null}
          {(q.data || []).map((s) => (
            <li key={s.stl_id}>
              <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => { onPick(s); setOpen(false); }} className="block w-full px-3 py-1.5 text-left hover:bg-teal-50">
                {s.stl_no}
              </button>
            </li>
          ))}
          {!q.isLoading && !(q.data || []).length ? <li className="px-3 py-1.5 text-slate-400">No style found</li> : null}
        </ul>
      ) : null}
    </div>
  );
}

/** A master figure that is typed in. */
function Cell({ label, title, value, onChange, readOnly, disabled }) {
  return (
    <label className="flex w-[84px] flex-col gap-0.5" title={title || label}>
      <span className={`truncate ${fieldLabel}`}>{label}</span>
      <input
        type="text"
        inputMode="decimal"
        value={show(value)}
        onChange={onChange}
        readOnly={readOnly}
        disabled={disabled}
        className={`h-8 w-full rounded-lg border px-2 text-center text-sm font-semibold tabular-nums focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-100 ${readOnly || disabled ? "border-slate-200 bg-slate-100 text-slate-600" : "border-slate-300 bg-white text-slate-900 hover:border-teal-400"}`}
      />
    </label>
  );
}

/** "Add Operations": the unit's configured operations of one part. */
function OperationPicker({ part, onClose, onConfirm }) {
  const unitId = useAuthStore((s) => s.unitId);
  const listQ = useQuery({
    queryKey: ["lp-bulletin-part-ops", String(unitId), String(part.part_id)],
    queryFn: () =>
      api
        .get("/line-planner/erp/bulletin-part-operations/", { params: { part_id: part.part_id } })
        .then((r) => r.data),
  });
  const all = listQ.data || [];
  const [search, setSearch] = useState({ operation: "", machine: "" });
  const [checked, setChecked] = useState([]); // oc ids, in the order they will be added
  const [dragFrom, setDragFrom] = useState(null);

  const added = useMemo(() => new Set(part.operations.map((o) => o.oc_id).filter(Boolean)), [part]);
  const visible = useMemo(() => {
    const op = search.operation.trim().toLowerCase();
    const mc = search.machine.trim().toLowerCase();
    return all.filter(
      (o) =>
        (!op || String(o.operation_name || "").toLowerCase().includes(op)) &&
        (!mc || String(o.machine_name || "").toLowerCase().includes(mc))
    );
  }, [all, search]);
  const selectable = visible.filter((o) => !added.has(o.oc_id));
  const allVisibleChecked = selectable.length > 0 && selectable.every((o) => checked.includes(o.oc_id));
  const picked = checked.map((id) => all.find((o) => o.oc_id === id)).filter(Boolean);

  const toggle = (o) => {
    if (added.has(o.oc_id)) return;
    setChecked((c) => (c.includes(o.oc_id) ? c.filter((x) => x !== o.oc_id) : [...c, o.oc_id]));
  };
  // tick / untick only what is visible now; keep what was ticked under another search
  const toggleVisible = (on) => {
    const ids = selectable.map((o) => o.oc_id);
    setChecked((c) => (on ? [...c, ...ids.filter((id) => !c.includes(id))] : c.filter((id) => !ids.includes(id))));
  };
  const move = (from, to) => {
    if (to < 0 || to >= checked.length || from === to) return;
    setChecked((c) => {
      const next = c.slice();
      next.splice(to, 0, next.splice(from, 1)[0]);
      return next;
    });
  };

  return (
    <div className="fixed inset-0 z-[60] flex flex-col bg-white">
      <div className="flex items-center justify-between gap-3 border-b border-slate-200 bg-teal-600 px-4 py-2.5 text-white">
        <div className="flex items-center gap-2">
          <button type="button" onClick={onClose} title="Back" className="rounded-md border border-white/60 p-1 hover:bg-white/10">
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h3 className="text-base font-semibold">{part.part_name} Operation List</h3>
        </div>
        <button
          type="button"
          onClick={() => (picked.length ? onConfirm(picked) : toast.error("Please select at least one operation!"))}
          className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-teal-700 hover:bg-teal-50"
        >
          <CheckCircle2 className="h-4 w-4" /> Confirm{picked.length ? ` (${picked.length} new)` : ""}
        </button>
      </div>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="min-h-0 flex-1 overflow-auto">
          <table className="w-full border-separate border-spacing-0 text-[13px]">
            <thead className="sticky top-0 z-10">
              <tr className="bg-slate-100 text-center text-slate-700">
                <th className="w-10 border-b border-slate-200 px-2 py-2">
                  <input type="checkbox" checked={allVisibleChecked} onChange={(e) => toggleVisible(e.target.checked)} />
                </th>
                <th className="w-12 border-b border-slate-200 px-2 py-2">Sl.</th>
                <th className="border-b border-slate-200 px-2 py-2 text-left">Operation</th>
                <th className="border-b border-slate-200 px-2 py-2">MC</th>
                <th className="border-b border-slate-200 px-2 py-2">S.M.V</th>
                <th className="border-b border-slate-200 px-2 py-2">TGT./HR.</th>
                <th className="border-b border-slate-200 px-2 py-2">Pressure Foots</th>
                <th className="border-b border-slate-200 px-2 py-2">Folder</th>
                <th className="border-b border-slate-200 px-2 py-2">Attachment &amp; Gauge</th>
              </tr>
              <tr className="bg-white">
                <th className="border-b border-slate-200" />
                <th className="border-b border-slate-200" />
                <th className="border-b border-slate-200 px-2 py-1.5">
                  <input type="text" autoComplete="off" value={search.operation} onChange={(e) => setSearch((s) => ({ ...s, operation: e.target.value }))} placeholder="Search operation..." className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs font-normal focus:border-teal-400 focus:outline-none" />
                </th>
                <th className="border-b border-slate-200 px-2 py-1.5">
                  <input type="text" autoComplete="off" value={search.machine} onChange={(e) => setSearch((s) => ({ ...s, machine: e.target.value }))} placeholder="Search M/C..." className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs font-normal focus:border-teal-400 focus:outline-none" />
                </th>
                <th className="border-b border-slate-200" colSpan={5} />
              </tr>
            </thead>
            <tbody>
              {listQ.isLoading ? (
                <tr><td colSpan={9} className="px-3 py-8 text-center text-slate-400">Loading…</td></tr>
              ) : visible.length === 0 ? (
                <tr><td colSpan={9} className="px-3 py-8 text-center font-semibold text-rose-600">No Records Found</td></tr>
              ) : (
                visible.map((o, i) => {
                  const isAdded = added.has(o.oc_id);
                  const isChecked = checked.includes(o.oc_id);
                  return (
                    <tr
                      key={o.oc_id}
                      onClick={() => toggle(o)}
                      className={`cursor-pointer ${isAdded ? "bg-slate-50 text-slate-400" : isChecked ? "bg-teal-50" : "hover:bg-slate-50"}`}
                    >
                      <td className={`${td} text-center`} onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" disabled={isAdded} checked={isAdded || isChecked} onChange={() => toggle(o)} />
                      </td>
                      <td className={`${td} text-center`}>{i + 1}</td>
                      <td className={`${td} whitespace-nowrap`}>
                        {o.operation_name}
                        {isAdded ? <span className="ml-1.5 rounded bg-slate-200 px-1 text-[10px] font-semibold text-slate-600">Added</span> : null}
                      </td>
                      <td className={`${td} whitespace-nowrap text-center`}>{o.machine_name}</td>
                      <td className={`${td} text-center tabular-nums`}>{num(o.smv).toFixed(2)}</td>
                      <td className={`${td} text-center tabular-nums`}>{num(o.tgt_per_hr).toFixed(2)}</td>
                      <td className={`${td} whitespace-nowrap text-center`}>{o.pf_name}</td>
                      <td className={`${td} whitespace-nowrap text-center`}>{o.folder_name}</td>
                      <td className={`${td} whitespace-nowrap text-center`}>{o.guide_name}</td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <aside className="flex max-h-[40vh] w-full flex-col border-t border-slate-200 bg-slate-50 lg:max-h-none lg:w-80 lg:border-l lg:border-t-0">
          <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700">
            <span>Selected ({part.operations.length + picked.length})</span>
            <button type="button" disabled={!picked.length} onClick={() => setChecked([])} className="rounded-md border border-rose-300 px-2 py-0.5 text-xs font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50">
              Clear
            </button>
          </div>
          <ol className="min-h-0 flex-1 overflow-auto">
            {part.operations.map((o, i) => (
              <li key={o._key} className="flex items-center gap-2 border-b border-slate-200 px-3 py-1.5 text-xs text-slate-500">
                <span className="w-5 text-right tabular-nums">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{o.operation_name}</span>
                  <small className="block text-slate-400">{o.machine_name} · {show(o.smv)}</small>
                </span>
                <span className="rounded bg-slate-200 px-1 text-[10px] font-semibold text-slate-600">Added</span>
              </li>
            ))}
            {picked.map((o, i) => (
              <li
                key={o.oc_id}
                draggable
                onDragStart={() => setDragFrom(i)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  if (dragFrom !== null) move(dragFrom, i);
                  setDragFrom(null);
                }}
                onDragEnd={() => setDragFrom(null)}
                className="flex items-center gap-2 border-b border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-700"
              >
                <GripVertical className="h-3.5 w-3.5 flex-shrink-0 cursor-grab text-slate-400" aria-label="Drag to reorder" />
                <span className="w-5 text-right tabular-nums">{part.operations.length + i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{o.operation_name}</span>
                  <small className="block text-slate-400">{o.machine_name} · {num(o.smv).toFixed(2)}</small>
                </span>
                <button type="button" title="Move up" disabled={i === 0} onClick={() => move(i, i - 1)} className="text-slate-500 disabled:opacity-30">
                  <ArrowUp className="h-3.5 w-3.5" />
                </button>
                <button type="button" title="Move down" disabled={i === picked.length - 1} onClick={() => move(i, i + 1)} className="text-slate-500 disabled:opacity-30">
                  <ArrowDown className="h-3.5 w-3.5" />
                </button>
                <button type="button" title="Remove" onClick={() => setChecked((c) => c.filter((x) => x !== o.oc_id))} className="text-rose-500">
                  <X className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
            {part.operations.length + picked.length === 0 ? (
              <li className="p-3 text-xs text-slate-400">Nothing selected yet.</li>
            ) : null}
          </ol>
        </aside>
      </div>
    </div>
  );
}
