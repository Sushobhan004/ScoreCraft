import React, { useEffect, useMemo, useState } from "react";
import { Bell, Download, FileSpreadsheet, FileText, TrendingUp } from "lucide-react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import type { Exam, RegisterRow } from "../types/api";

export const ResultRegisterPage: React.FC = () => {
  const [exams, setExams] = useState<Exam[]>([]);
  const [examId, setExamId] = useState("");
  const [rows, setRows] = useState<RegisterRow[]>([]);
  const [latestExport, setLatestExport] = useState<{ id: string; export_version: number; generated_at: string } | null>(null);
  const [nameFilter, setNameFilter] = useState("");
  const [rollFilter, setRollFilter] = useState("");
  const [setFilter, setSetFilter] = useState("");
  const [sortBy, setSortBy] = useState("serial_number");
  const [sortDir, setSortDir] = useState("asc");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest<Exam[]>("/exams")
      .then((list) => {
        setExams(list);
        if (list.length > 0) setExamId(list[0].id);
      })
      .catch(() => {});
  }, []);

  const loadRegister = async () => {
    if (!examId) return;
    setError("");
    const params = new URLSearchParams({ sort_by: sortBy, sort_dir: sortDir });
    if (nameFilter) params.set("name", nameFilter);
    if (rollFilter) params.set("roll_number", rollFilter);
    if (setFilter) params.set("set_code", setFilter);

    const res = await apiRequest<{
      results: RegisterRow[];
      latest_export: { id: string; export_version: number; generated_at: string } | null;
    }>(`/admin/exams/${examId}/student-results?${params.toString()}`);
    setRows(res.results);
    setLatestExport(res.latest_export);
  };

  useEffect(() => {
    loadRegister().catch((err) => setError(err instanceof Error ? err.message : "Failed to load register"));
  }, [examId, sortBy, sortDir]);

  const handleNotify = async () => {
    if (!latestExport) return;
    setNotice("");
    await apiRequest(`/admin/exports/${latestExport.id}/notify`, { method: "POST", body: JSON.stringify({}) });
    setNotice(`Administrator notification dispatched for export v${latestExport.export_version}.`);
  };

  const summary = useMemo(() => {
    if (rows.length === 0) {
      return { count: 0, avgAccuracy: 0, totalCorrect: 0, totalIncorrect: 0, totalBlank: 0, revisions: 0 };
    }
    let accSum = 0;
    let totalCorrect = 0;
    let totalIncorrect = 0;
    let totalBlank = 0;
    let revisions = 0;
    for (const r of rows) {
      accSum += Number(r.accuracy) || 0;
      totalCorrect += r.correct_answers || 0;
      totalIncorrect += r.incorrect_answers || 0;
      totalBlank += r.unattempted || 0;
      revisions += r.revision_count || 0;
    }
    return {
      count: rows.length,
      avgAccuracy: accSum / rows.length,
      totalCorrect,
      totalIncorrect,
      totalBlank,
      revisions,
    };
  }, [rows]);

  const totalAnswers = summary.totalCorrect + summary.totalIncorrect + summary.totalBlank;

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Centralized Examination Result Register</h2>
          <span className="page-subtitle">
            PostgreSQL-backed immutable register with versioned Excel (.xlsx) and PDF summaries.
          </span>
        </div>
        {examId && (
          <div className="header-actions">
            <a className="btn btn-success" href={`/api/v1/admin/exams/${examId}/export/excel?refresh=1`}>
              <FileSpreadsheet size={16} aria-hidden="true" /> Download Excel Register
            </a>
            <a className="btn btn-pdf" href={`/api/v1/admin/exams/${examId}/export/pdf?refresh=1`}>
              <FileText size={16} aria-hidden="true" /> PDF Summary
            </a>
            {latestExport && (
              <button type="button" className="btn btn-warning" onClick={handleNotify}>
                <Bell size={15} aria-hidden="true" /> Notify Admin (v{latestExport.export_version})
              </button>
            )}
          </div>
        )}
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-success">{notice}</div>}

      {rows.length > 0 && (
        <div className="grid-4" style={{ marginBottom: 16 }}>
          <div className="stat-card">
            <div className="stat-label">Finalized Students</div>
            <div className="stat-value mono">{summary.count}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Mean Accuracy</div>
            <div className="stat-value mono">{summary.avgAccuracy.toFixed(1)}%</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Correct / Wrong / Blank</div>
            <div className="stat-value mono">
              {summary.totalCorrect} / {summary.totalIncorrect} / {summary.totalBlank}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Audited Revisions</div>
            <div className="stat-value mono">{summary.revisions}</div>
          </div>
        </div>
      )}

      {totalAnswers > 0 && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <TrendingUp size={17} aria-hidden="true" /> Response Accuracy Breakdown
            </h3>
            <span className="mono" style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
              {totalAnswers} total responses
            </span>
          </div>
          <div className="chart-list">
            {[
              { label: "Correct Answers", count: summary.totalCorrect, color: "#059669" },
              { label: "Incorrect / Multi-Marked", count: summary.totalIncorrect, color: "#dc2626" },
              { label: "Blank / Unattempted", count: summary.totalBlank, color: "#64748b" },
            ].map((bar) => {
              const pct = (bar.count / totalAnswers) * 100;
              return (
                <div key={bar.label} className="chart-row">
                  <div className="chart-row-meta">
                    <span className="chart-row-label">{bar.label}</span>
                    <span className="mono" style={{ color: "var(--text-muted)" }}>
                      {bar.count} ({pct.toFixed(1)}%)
                    </span>
                  </div>
                  <div className="chart-bar-track">
                    <div className="chart-bar-fill" style={{ width: `${pct}%`, background: bar.color }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="card">
        <div className="grid-4" style={{ alignItems: "end" }}>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="reg-exam">Examination</label>
            <select id="reg-exam" className="select" value={examId} onChange={(e) => setExamId(e.target.value)}>
              {exams.map((ex) => (
                <option key={ex.id} value={ex.id}>
                  {ex.name} ({ex.exam_date})
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="reg-name">Filter by Student Name</label>
            <input
              id="reg-name"
              className="input"
              value={nameFilter}
              onChange={(e) => setNameFilter(e.target.value)}
              placeholder="Search name..."
            />
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="reg-roll">Filter by Roll Number</label>
            <input
              id="reg-roll"
              className="input mono"
              value={rollFilter}
              onChange={(e) => setRollFilter(e.target.value)}
              placeholder="Roll number..."
            />
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "end" }}>
            <div className="field" style={{ marginBottom: 0, flex: 1 }}>
              <label htmlFor="reg-set">Set</label>
              <select id="reg-set" className="select" value={setFilter} onChange={(e) => setSetFilter(e.target.value)}>
                <option value="">All Sets</option>
                <option value="A">Set A</option>
                <option value="B">Set B</option>
                <option value="C">Set C</option>
                <option value="D">Set D</option>
              </select>
            </div>
            <button type="button" className="btn btn-primary" onClick={() => loadRegister()}>
              Apply
            </button>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <strong>Finalized Records ({rows.length})</strong>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <select
              className="select"
              style={{ width: 165 }}
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              aria-label="Sort register by"
            >
              <option value="serial_number">Serial Number</option>
              <option value="name">Student Name</option>
              <option value="roll_number">Roll Number</option>
              <option value="total_marks">Total Marks</option>
              <option value="evaluated_at">Evaluated At</option>
            </select>
            <button type="button" className="btn btn-sm" onClick={() => setSortDir((d) => (d === "asc" ? "desc" : "asc"))}>
              {sortDir.toUpperCase()}
            </button>
          </div>
        </div>

        {rows.length === 0 ? (
          <p style={{ color: "var(--text-muted)", fontSize: "0.86rem", margin: 0 }}>
            No finalized results recorded for this examination filter yet.
          </p>
        ) : (
          <>
            <div className="table-wrap desktop-table-only">
              <table>
                <thead>
                  <tr>
                    <th>S.No</th>
                    <th>Student ID</th>
                    <th>Name</th>
                    <th>Roll No</th>
                    <th>Institution</th>
                    <th>Set</th>
                    <th>Q</th>
                    <th>Correct</th>
                    <th>Wrong</th>
                    <th>Blank</th>
                    <th>Marks</th>
                    <th>Max</th>
                    <th>Accuracy</th>
                    <th>Status</th>
                    <th>Report</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.evaluation_id}>
                      <td className="mono">{r.serial_number}</td>
                      <td className="mono">{r.student_id?.slice(0, 8) || "—"}</td>
                      <td>
                        <strong>{r.student_name}</strong>
                      </td>
                      <td className="mono">{r.roll_number}</td>
                      <td>{r.institution || "—"}</td>
                      <td>{r.paper_set}</td>
                      <td className="mono">{r.total_questions}</td>
                      <td className="mono">{r.correct_answers}</td>
                      <td className="mono">{r.incorrect_answers}</td>
                      <td className="mono">{r.unattempted}</td>
                      <td className="mono">
                        <strong>{r.total_marks}</strong>
                      </td>
                      <td className="mono">{r.maximum_marks}</td>
                      <td className="mono">{r.accuracy}%</td>
                      <td>
                        <StatusBadge status={r.evaluation_status} />
                        {r.revision_count > 0 && (
                          <span style={{ marginLeft: 4 }}>
                            <StatusBadge status="CORRECTED" label={`Rev ${r.revision_count}`} />
                          </span>
                        )}
                      </td>
                      <td>
                        <a className="btn btn-sm btn-pdf" href={`/api/v1/evaluations/${r.evaluation_id}/report.pdf`}>
                          <Download size={12} aria-hidden="true" /> PDF
                        </a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="mobile-cards-only">
              {rows.map((r) => (
                <div key={r.evaluation_id} className="mobile-data-card">
                  <div className="mobile-card-top">
                    <div>
                      <strong>
                        #{r.serial_number} — {r.student_name}
                      </strong>
                      <div className="mono" style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                        {r.roll_number} • Set {r.paper_set}
                      </div>
                    </div>
                    <StatusBadge status={r.evaluation_status} />
                  </div>

                  <div className="mobile-card-kv">
                    <div>
                      <div className="mobile-kv-label">Marks</div>
                      <div className="mono">
                        <strong>
                          {r.total_marks} / {r.maximum_marks}
                        </strong>
                      </div>
                    </div>
                    <div>
                      <div className="mobile-kv-label">Accuracy</div>
                      <div className="mono">{r.accuracy}%</div>
                    </div>
                    <div>
                      <div className="mobile-kv-label">C / W / B</div>
                      <div className="mono">
                        {r.correct_answers} / {r.incorrect_answers} / {r.unattempted}
                      </div>
                    </div>
                    <div>
                      <div className="mobile-kv-label">Institution</div>
                      <div>{r.institution || "—"}</div>
                    </div>
                  </div>

                  <div className="mobile-card-actions">
                    <a className="btn btn-sm btn-pdf btn-full-sm" href={`/api/v1/evaluations/${r.evaluation_id}/report.pdf`}>
                      <Download size={13} aria-hidden="true" /> Download PDF Report
                    </a>
                  </div>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
