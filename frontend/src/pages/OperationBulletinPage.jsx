import { useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ClipboardList,
  Copy,
  Eye,
  FileSpreadsheet,
  ListTree,
  Pencil,
  PlusCircle,
  Printer,
  Search,
} from "lucide-react";

import api from "../lib/api";
import OperationBulletin, { machineRequirement, num, show, sum } from "../components/planner/OperationBulletin";
import { useAuthStore } from "../store/useAuthStore";

/**
 * Operation Bulletin — the ERP's Operation Breakdown page
 * (erp.mbm.group/industrial_engineering/operation-breakdown): the OB list of
 * the active unit with Add New, Edit and View, plus Copy: a new bulletin that
 * starts from an existing one, for another style (or line).
 */
export default function OperationBulletinPage() {
  const [params, setParams] = useSearchParams();
  const editId = params.get("edit");
  const viewId = params.get("view");
  const readOnly = useAuthStore((s) => s.displayOnly);
  const copyId = readOnly ? null : params.get("copy"); // view-only accounts cannot add
  const isNew = params.get("new") === "1" && !readOnly; // view-only accounts cannot add
  const toList = () => setParams({});

  if (isNew) return <OperationBulletin key="new" obmId={null} onBack={toList} onSaved={toList} />;
  if (copyId) {
    return <OperationBulletin key={`copy-${copyId}`} obmId={null} copyFrom={copyId} onBack={toList} onSaved={toList} />;
  }
  if (editId) return <OperationBulletin key={editId} obmId={editId} onBack={toList} onSaved={toList} />;
  if (viewId) return <BulletinDetails obmId={viewId} onBack={toList} />;
  return (
    <BulletinList
      onNew={() => setParams({ new: "1" })}
      onEdit={(id) => setParams({ edit: String(id) })}
      onCopy={(id) => setParams({ copy: String(id) })}
      onView={(id) => setParams({ view: String(id) })}
    />
  );
}

// ------------------------------------------------------------------ list

const COLUMNS = [
  { key: "unit_name", title: "Unit" },
  { key: "buyer_name", title: "Buyer" },
  { key: "style", title: "Style" },
  { key: "line_name", title: "Line" },
  { key: "total_manpower", title: "Manpower", short: "MP", numeric: true },
  { key: "total_smv", title: "SMV", numeric: true },
  { key: "pitch_time", title: "Pitch Time", short: "Pitch", numeric: true },
  { key: "efficiency", title: "Efficiency", short: "Eff. %", numeric: true },
  { key: "planed_working_hour", title: "Plan. Working Hr.", short: "Hrs", numeric: true },
];
const PAGE_SIZES = [10, 25, 50, 100, "All"];

function BulletinList({ onNew, onEdit, onCopy, onView }) {
  const token = useAuthStore((s) => s.accessToken);
  const readOnly = useAuthStore((s) => s.displayOnly);
  const listQ = useQuery({
    queryKey: ["lp-erp-styles"],
    queryFn: () => api.get("/line-planner/erp/styles/").then((r) => r.data),
    enabled: !!token,
  });
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState({});
  const [sort, setSort] = useState({ key: null, dir: "asc" });
  const [pageSize, setPageSize] = useState(25);
  const [page, setPage] = useState(1);

  const all = useMemo(
    () =>
      (listQ.data?.results ?? []).map((r) => ({
        ...r,
        style: [r.stl_no, r.se_name].filter(Boolean).join(" "),
        line_name: `${r.hr_line_name} (${r.hr_floor_name})`,
      })),
    [listQ.data]
  );

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    let out = all.filter(
      (r) =>
        (!q || COLUMNS.some((c) => String(r[c.key] ?? "").toLowerCase().includes(q))) &&
        COLUMNS.every((c) => {
          const f = (filters[c.key] || "").trim().toLowerCase();
          return !f || String(r[c.key] ?? "").toLowerCase().includes(f);
        })
    );
    if (sort.key) {
      const col = COLUMNS.find((c) => c.key === sort.key);
      const dir = sort.dir === "asc" ? 1 : -1;
      out = out.slice().sort((a, b) =>
        col?.numeric
          ? (num(a[sort.key]) - num(b[sort.key])) * dir
          : String(a[sort.key] ?? "").localeCompare(String(b[sort.key] ?? "")) * dir
      );
    }
    return out;
  }, [all, search, filters, sort]);

  const size = pageSize === "All" ? Math.max(rows.length, 1) : pageSize;
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const current = Math.min(page, pages);
  const visible = rows.slice((current - 1) * size, current * size);
  const first = rows.length ? (current - 1) * size + 1 : 0;

  const toggleSort = (key) =>
    setSort((s) => (s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: "asc" }));

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold text-slate-900">
            <ClipboardList className="h-6 w-6 text-primary" /> Operation Bulletin
          </h1>
          <p className="text-sm text-slate-600">
            Operation breakdown (OB) list of this unit — the same bulletins as the ERP.
          </p>
        </div>
        {!readOnly ? (
          <button type="button" onClick={onNew} className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700">
            <PlusCircle className="h-4 w-4" /> Add New
          </button>
        ) : null}
      </header>

      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
          <label className="flex items-center gap-2 text-sm text-slate-600">
            Show
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(e.target.value === "All" ? "All" : Number(e.target.value));
                setPage(1);
              }}
              className="h-9 rounded-lg border border-slate-200 bg-white px-2 text-sm focus:border-teal-400 focus:outline-none"
            >
              {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
            entries
            <span className="ml-1 rounded-full bg-teal-50 px-2 py-0.5 text-xs font-semibold text-teal-700">
              {rows.length === all.length ? `${all.length} bulletins` : `${rows.length} of ${all.length}`}
            </span>
          </label>
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search style, buyer, line…"
              className="h-9 w-72 max-w-full rounded-lg border border-slate-200 pl-9 pr-3 text-sm focus:border-teal-400 focus:outline-none focus:ring-2 focus:ring-teal-100"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="bg-teal-600 text-white">
                <th className="w-12 px-3 py-2.5 text-center text-xs font-semibold uppercase tracking-wide">SL</th>
                {COLUMNS.map((c) => (
                  <th key={c.key} className={`whitespace-nowrap px-3 py-2.5 text-xs font-semibold uppercase tracking-wide ${c.numeric ? "w-20 text-right" : "text-left"}`}>
                    <button type="button" onClick={() => toggleSort(c.key)} className="inline-flex items-center gap-1 uppercase tracking-wide hover:text-teal-100" title={`Sort by ${c.title}`}>
                      {c.short || c.title}
                      {sort.key === c.key ? (
                        sort.dir === "asc" ? <ArrowUp className="h-3.5 w-3.5" /> : <ArrowDown className="h-3.5 w-3.5" />
                      ) : null}
                    </button>
                  </th>
                ))}
                {/* stays in view on wide screens while the other columns scroll */}
                <th className={`bg-teal-600 px-3 py-2.5 text-center text-xs font-semibold uppercase tracking-wide ${stickyCol}`}>Action</th>
              </tr>
              <tr className="bg-slate-50">
                <td className="border-b border-slate-200" />
                {COLUMNS.map((c) => (
                  <td key={c.key} className="border-b border-slate-200 px-2 py-1.5">
                    <input
                      type="text"
                      value={filters[c.key] || ""}
                      onChange={(e) => {
                        setFilters((f) => ({ ...f, [c.key]: e.target.value }));
                        setPage(1);
                      }}
                      placeholder="Filter"
                      aria-label={`Filter by ${c.title}`}
                      className={`h-7 w-full rounded-md border border-slate-200 bg-white px-2 text-xs placeholder:text-slate-300 focus:border-teal-400 focus:outline-none ${c.numeric ? "min-w-[56px] text-right" : "min-w-[72px]"}`}
                    />
                  </td>
                ))}
                <td className={`border-b border-slate-200 bg-slate-50 ${stickyCol}`} />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {listQ.isLoading ? (
                <tr><td colSpan={11} className="px-4 py-10 text-center text-slate-400">Loading…</td></tr>
              ) : visible.length === 0 ? (
                <tr><td colSpan={11} className="px-4 py-10 text-center text-slate-400">No operation bulletin found.</td></tr>
              ) : (
                visible.map((r, i) => (
                  <tr key={r.obm_id} className="group hover:bg-teal-50/40">
                    <td className="px-3 py-2.5 text-center text-xs tabular-nums text-slate-400">{first + i}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-slate-600">{r.unit_name}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-slate-700">{r.buyer_name}</td>
                    {/* the style takes the room the narrow figures leave */}
                    <td className="min-w-[260px] px-3 py-2.5">
                      <button
                        type="button"
                        onClick={() => onEdit(r.obm_id)}
                        title={readOnly ? "Open this bulletin" : "Edit this bulletin"}
                        className="text-left font-semibold text-slate-900 hover:text-teal-700 hover:underline"
                      >
                        {r.stl_no}
                      </button>
                      {r.se_name ? (
                        <span className="ml-2 inline-block rounded bg-slate-100 px-1.5 py-0.5 align-middle text-[11px] font-medium text-slate-500">{r.se_name}</span>
                      ) : null}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5">
                      <span className="font-medium text-slate-800">{r.hr_line_name}</span>
                      {r.hr_floor_name ? <span className="ml-1.5 text-xs text-slate-400">{r.hr_floor_name}</span> : null}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{show(r.total_manpower)}</td>
                    <td className="px-3 py-2.5 text-right font-semibold tabular-nums text-slate-900">{show(r.total_smv)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{show(r.pitch_time)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{show(r.efficiency)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{show(r.planed_working_hour)}</td>
                    <td className={`bg-white px-3 py-1.5 group-hover:bg-teal-50 ${stickyCol}`}>
                      <div className="flex items-center justify-center gap-1.5">
                        <button type="button" onClick={() => onEdit(r.obm_id)} title={readOnly ? "Open" : "Edit"} aria-label={`${readOnly ? "Open" : "Edit"} ${r.style}`} className={`${iconBtn} border-teal-200 text-teal-700 hover:border-teal-600 hover:bg-teal-600 hover:text-white`}>
                          <Pencil className="h-4 w-4" />
                        </button>
                        {!readOnly ? (
                          <button type="button" onClick={() => onCopy(r.obm_id)} title="Copy — a new bulletin from this one" aria-label={`Copy ${r.style}`} className={`${iconBtn} border-amber-200 text-amber-600 hover:border-amber-500 hover:bg-amber-500 hover:text-white`}>
                            <Copy className="h-4 w-4" />
                          </button>
                        ) : null}
                        <button type="button" onClick={() => onView(r.obm_id)} title="View — details, print, Excel" aria-label={`View ${r.style}`} className={`${iconBtn} border-slate-200 text-slate-600 hover:border-slate-700 hover:bg-slate-700 hover:text-white`}>
                          <Eye className="h-4 w-4" />
                        </button>
                        <Link to={`/line-layout?style=${r.obm_id}`} title="Line Layout of this style: its saved layout, or the form to generate one" aria-label={`Line Layout of ${r.style}`} className={`${iconBtn} border-blue-200 text-blue-600 hover:border-blue-600 hover:bg-blue-600 hover:text-white`}>
                          <ListTree className="h-4 w-4" />
                        </Link>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-4 py-3 text-sm text-slate-600">
          <span>
            Showing {first} to {Math.min(current * size, rows.length)} of {rows.length} entries
            {rows.length !== all.length ? ` (filtered from ${all.length})` : ""}
          </span>
          <div className="flex items-center gap-1">
            <button type="button" disabled={current <= 1} onClick={() => setPage(current - 1)} className="rounded-md border border-slate-200 px-2.5 py-1 hover:bg-slate-50 disabled:opacity-40">
              Previous
            </button>
            <span className="rounded-md bg-teal-600 px-2.5 py-1 font-semibold text-white">{current}</span>
            <span className="px-1">of {pages}</span>
            <button type="button" disabled={current >= pages} onClick={() => setPage(current + 1)} className="rounded-md border border-slate-200 px-2.5 py-1 hover:bg-slate-50 disabled:opacity-40">
              Next
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

// the Action column stays in view on wide screens while the others scroll
const stickyCol = "lg:sticky lg:right-0 lg:shadow-[-8px_0_8px_-8px_rgba(15,23,42,0.18)]";
// an action of a row: an icon, its name in the tooltip
const iconBtn =
  "inline-flex h-8 w-8 items-center justify-center rounded-lg border bg-white transition focus:outline-none focus:ring-2 focus:ring-teal-200";

// ------------------------------------------------------------------ details (View)

const DETAIL_COLUMNS = [
  "SL.NO", "Part", "Operation", "MC", "S.M.V", "TGT./HR.", "TML", "AML", "OP", "HP",
  "Layout ID", "Employee ID", "Pressure Foots", "Folder", "Attachment & Gauge", "Remarks",
];
const REPORT_CSS = `
  body{font-family:Arial,Helvetica,sans-serif;font-size:11px;color:#111;margin:12px}
  h2{font-size:15px;text-align:center;margin:0 0 8px}
  table{border-collapse:collapse;width:100%;margin-bottom:10px}
  td,th{border:1px solid #999;padding:3px 6px;vertical-align:middle}
  th{background:#0796a5;color:#fff}
  .c{text-align:center}.b{font-weight:bold}.red{color:#c00;font-weight:bold}
  .auto{width:auto}
`;

function BulletinDetails({ obmId, onBack }) {
  const token = useAuthStore((s) => s.accessToken);
  const printRef = useRef(null);
  const bulletinQ = useQuery({
    queryKey: ["lp-bulletin", String(obmId)],
    queryFn: () => api.get(`/line-planner/erp/bulletin/${obmId}/`).then((r) => r.data),
    enabled: !!token,
  });
  const shipQ = useQuery({
    queryKey: ["lp-bulletin-shipment", String(obmId)],
    queryFn: () => api.get(`/line-planner/erp/bulletin/${obmId}/shipment/`).then((r) => r.data),
    enabled: !!token,
  });
  const attrsQ = useQuery({
    queryKey: ["lp-bulletin-attributes", String(useAuthStore.getState().unitId)],
    queryFn: () => api.get("/line-planner/erp/bulletin-attributes/").then((r) => r.data),
    enabled: !!token,
    staleTime: 10 * 60 * 1000,
  });

  const m = bulletinQ.data?.master;
  const parts = bulletinQ.data?.parts ?? [];
  const ops = parts.flatMap((p) => p.operations);
  const manual = useMemo(() => new Set(attrsQ.data?.manual_mc_ids || [59, 60]), [attrsQ.data]);
  const machines = useMemo(() => machineRequirement(ops, manual), [ops, manual]);

  const reportHtml = () =>
    `<html><head><meta charset="utf-8"><title>Operation Breakdown</title><style>${REPORT_CSS}</style></head>` +
    `<body><h2>Operation Breakdown Details</h2>${printRef.current?.innerHTML || ""}</body></html>`;

  function printReport() {
    const w = window.open("", "_blank", "width=1100,height=800");
    if (!w) return;
    w.document.write(reportHtml());
    w.document.close();
    w.focus();
    w.print();
  }

  function downloadExcel() {
    const blob = new Blob(["\ufeff", reportHtml()], { type: "application/vnd.ms-excel" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `Operation-Breakdown-${(m?.style_name || obmId).toString().replace(/[^\w.-]+/g, "_")}.xls`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
      <div className="flex items-center justify-between gap-3 bg-gradient-to-r from-teal-600 to-cyan-600 px-4 py-3 text-white">
        <div className="flex items-center gap-2 text-base font-bold tracking-wide">
          <button type="button" onClick={onBack} title="Back to the list" className="rounded-md border border-white/60 p-1 hover:bg-white/10">
            <ChevronLeft className="h-4 w-4" />
          </button>
          Operation Breakdown Details
        </div>
        <div className="flex items-center gap-2">
          <button type="button" disabled={!m} onClick={printReport} title="Print Report" className="rounded-lg bg-white p-2 text-teal-700 hover:bg-teal-50 disabled:opacity-60">
            <Printer className="h-4 w-4" />
          </button>
          <button type="button" disabled={!m} onClick={downloadExcel} title="Download Excel" className="rounded-lg bg-emerald-500 p-2 text-white hover:bg-emerald-600 disabled:opacity-60">
            <FileSpreadsheet className="h-4 w-4" />
          </button>
        </div>
      </div>

      {!m ? (
        <div className="px-4 py-10 text-center text-sm text-slate-500">
          {bulletinQ.isError ? "Could not load the operation bulletin." : "Loading…"}
        </div>
      ) : (
        <div ref={printRef} className="ob-report space-y-3 overflow-x-auto p-3 text-[13px]">
          <table className="w-full border-collapse">
            <tbody>
              <DetailRow cells={[["BUYER", m.buyer_name], ["STYLE", m.style_name], ["LINE NO", m.line_name]]} />
              <DetailRow cells={[["NO OF OPERATOR (PLANED)", m.no_of_operator], ["NO OF HELPER (PLANED)", m.no_of_helper], ["TOTAL MANPOWER", m.total_manpower]]} />
              <DetailRow cells={[["ORDER QTY", m.order_qty], ["SEWING START DATE", shipQ.data?.sewing_date], ["SHIPMENT DATE", shipQ.data?.shipment_date, "red"]]} />
              <DetailRow cells={[["MACHINE SMV", m.machine_smv], ["MANUAL SMV", m.manual_smv], ["TOTAL SMV", m.total_smv]]} />
              <DetailRow cells={[["PCS PLANED WORKING HOUR", m.planed_working_hour], ["PLANED TARGET", m.planed_target], ["Efficiency %", `${show(m.efficiency)}%`]]} />
              <DetailRow
                cells={[
                  [`TARGET 100% EFFICIENCY (${show(m.planed_working_hour)} HRS)`, m.target_hndrd_eff_ten_hrs],
                  [`TARGET ${show(m.efficiency)}% EFFICIENCY (${show(m.planed_working_hour)} HRS)`, m.target_given_eff_ten_hrs],
                  [`TARGET ${show(m.efficiency)}% EFFICIENCY (01 HRS)`, m.target_given_eff_one_hrs],
                ]}
              />
              <DetailRow cells={[["PITCH TIME", m.pitch_time], ["", ""], ["", ""]]} />
            </tbody>
          </table>

          <table className="w-full border-collapse">
            <thead>
              <tr>
                {DETAIL_COLUMNS.map((c) => (
                  <th key={c} className="border border-slate-300 bg-teal-600 px-2 py-1.5 text-center font-semibold text-white">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {parts.map((part) =>
                part.operations.map((op, j) => (
                  <tr key={op.id}>
                    <td className={`${dtd} c text-center`}>{op.sl}</td>
                    {j === 0 ? (
                      <td className={`${dtd} b align-top font-semibold`} rowSpan={part.operations.length}>{part.part_name}</td>
                    ) : null}
                    <td className={`${dtd} whitespace-nowrap`}>{op.operation_name}</td>
                    <td className={`${dtd} whitespace-nowrap`}>{op.machine_name}</td>
                    <td className={`${dtd} c text-center`}>{show(op.smv)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.tgt_per_hr)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.tml)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.aml)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.op)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.hp)}</td>
                    <td className={`${dtd} c text-center`}>{show(op.layout_id)}</td>
                    <td className={`${dtd} whitespace-nowrap`}>
                      {show(op.employee_id)}
                      {op.employee_id && op.employee_name ? ` - ${op.employee_name}` : ""}
                    </td>
                    <td className={dtd}>{show(op.pf_name)}</td>
                    <td className={dtd}>{show(op.folder_name)}</td>
                    <td className={dtd}>{show(op.guide_name)}</td>
                    <td className={dtd}>{show(op.remarks)}</td>
                  </tr>
                ))
              )}
              <tr className="font-bold">
                <td className={`${dtd} b`} colSpan={4}>Total</td>
                <td className={`${dtd} c b text-center`}>{sum(ops, "smv").toFixed(2)}</td>
                <td className={dtd} colSpan={2} />
                <td className={`${dtd} c b text-center`}>{sum(ops, "aml").toFixed(2)}</td>
                <td className={`${dtd} c b text-center`}>{sum(ops, "op").toFixed(2)}</td>
                <td className={`${dtd} c b text-center`}>{sum(ops, "hp").toFixed(2)}</td>
                <td className={dtd} colSpan={6} />
              </tr>
            </tbody>
          </table>

          {machines.rows > 0 ? (
            <table className="auto border-collapse">
              <thead>
                <tr>
                  <th colSpan={6} className="border border-slate-300 bg-teal-600 px-3 py-1.5 text-center font-bold text-white">MACHINE REQUIREMENT</th>
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: machines.rows }, (_, r) => (
                  <tr key={r}>
                    {machines.cols.map((col, c) => [
                      <td key={`n${c}`} className={dtd}>{col[r]?.name || ""}</td>,
                      <td key={`t${c}`} className={`${dtd} c text-center`}>{col[r]?.total ?? ""}</td>,
                    ])}
                  </tr>
                ))}
                <tr className="font-bold">
                  <td colSpan={2} className={`${dtd} c b text-center`}>Total Op/Hp</td>
                  <td className={`${dtd} c b text-center`}>{machines.opTotal}</td>
                  <td className={`${dtd} c b text-center`}>{machines.hpTotal}</td>
                  <td colSpan={2} className={`${dtd} c b text-center`}>{machines.opTotal + machines.hpTotal}</td>
                </tr>
              </tbody>
            </table>
          ) : null}
        </div>
      )}
    </div>
  );
}

const dtd = "border border-slate-300 px-2 py-1";

function DetailRow({ cells }) {
  return (
    <tr>
      {cells.map(([label, value, tone], i) => [
        <td key={`l${i}`} className={`${dtd} b font-semibold`}>{label}</td>,
        <td key={`v${i}`} className={`${dtd} ${tone === "red" ? "red font-bold text-rose-600" : ""}`}>{show(value)}</td>,
      ])}
    </tr>
  );
}
