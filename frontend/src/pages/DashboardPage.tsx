import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  BarChart3,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  FileSpreadsheet,
  FileWarning,
  GraduationCap,
  TrendingUp,
  Upload,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import type { EvaluationSummary, Exam, StudentSubmission, UserInfo } from "../types/api";

interface StudentBasic {
  id: string;
}

export const DashboardPage: React.FC<{ user: UserInfo }> = ({ user }) => {
  const [exams, setExams] = useState<Exam[]>([]);
  const [students, setStudents] = useState<StudentBasic[]>([]);
  const [submissions, setSubmissions] = useState<StudentSubmission[]>([]);
  const [evaluations, setEvaluations] = useState<EvaluationSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [hoveredStatus, setHoveredStatus] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiRequest<Exam[]>("/exams").then(setExams).catch(() => {}),
      apiRequest<StudentBasic[]>("/students").then(setStudents).catch(() => {}),
      apiRequest<StudentSubmission[]>("/submissions").then(setSubmissions).catch(() => {}),
      apiRequest<EvaluationSummary[]>("/evaluations").then(setEvaluations).catch(() => {}),
    ]).finally(() => setLoading(false));
  }, []);

  const needsAttention = useMemo(
    () =>
      submissions.filter(
        (s) => s.submission_status === "MANUAL_REVIEW" || s.submission_status === "IDENTITY_CONFIRMATION_REQUIRED"
      ),
    [submissions]
  );

  const finalized = useMemo(() => evaluations.filter((e) => e.status === "FINALIZED"), [evaluations]);

  const totalStudents = useMemo(() => {
    if (students.length > 0) return students.length;
    return new Set(submissions.map((s) => s.student_id)).size;
  }, [students, submissions]);

  const averageAccuracy = useMemo(() => {
    if (evaluations.length === 0) return null;
    const sum = evaluations.reduce((acc, ev) => acc + (Number(ev.accuracy_percentage) || 0), 0);
    return sum / evaluations.length;
  }, [evaluations]);

  const statusBreakdown = useMemo(() => {
    const counts: Record<string, number> = {
      FINALIZED: 0,
      READY_FOR_SCORING: 0,
      MANUAL_REVIEW: 0,
      IDENTITY_CONFIRMATION_REQUIRED: 0,
      FAILED: 0,
    };
    for (const s of submissions) {
      if (s.submission_status in counts) {
        counts[s.submission_status] += 1;
      } else {
        counts[s.submission_status] = (counts[s.submission_status] || 0) + 1;
      }
    }
    return [
      { key: "FINALIZED", label: "Finalized", count: counts.FINALIZED, color: "#16a34a" },
      { key: "READY_FOR_SCORING", label: "Ready for Scoring", count: counts.READY_FOR_SCORING, color: "#2563eb" },
      { key: "MANUAL_REVIEW", label: "Manual Review", count: counts.MANUAL_REVIEW, color: "#ea580c" },
      {
        key: "IDENTITY_CONFIRMATION_REQUIRED",
        label: "Identity Confirm",
        count: counts.IDENTITY_CONFIRMATION_REQUIRED,
        color: "#d97706",
      },
      { key: "FAILED", label: "Failed", count: counts.FAILED, color: "#dc2626" },
    ];
  }, [submissions]);

  const perExamStats = useMemo(() => {
    const map = new Map<string, { examName: string; totalPct: number; count: number }>();
    for (const ev of evaluations) {
      const pct = Number(ev.accuracy_percentage);
      if (Number.isNaN(pct)) continue;
      const cur = map.get(ev.exam_id) || { examName: ev.exam_name, totalPct: 0, count: 0 };
      cur.totalPct += pct;
      cur.count += 1;
      map.set(ev.exam_id, cur);
    }
    return Array.from(map.entries()).map(([id, item]) => ({
      examId: id,
      examName: item.examName,
      avgPct: item.count > 0 ? item.totalPct / item.count : 0,
      count: item.count,
    }));
  }, [evaluations]);

  const isPriv = user.roles.some((r) => r === "SUPER_ADMIN" || r === "REVIEWER");

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Operational Control Dashboard</h2>
          <span className="page-subtitle">
            Signed in as <strong>{user.username}</strong> ({user.roles.join(", ")})
          </span>
        </div>
        <div className="header-actions">
          <Link to="/submissions" className="btn btn-primary">
            <Upload size={16} aria-hidden="true" /> New Submission
          </Link>
          {isPriv && (
            <Link to="/register" className="btn btn-excel">
              <FileSpreadsheet size={16} aria-hidden="true" /> Result Register
            </Link>
          )}
        </div>
      </div>

      <div className="kpi-grid">
        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Total Exams</span>
            <span className="kpi-icon-pill kpi-indigo" aria-hidden="true">
              <BookOpen size={17} />
            </span>
          </div>
          {loading ? <div className="skeleton-bar" /> : <div className="stat-value mono">{exams.length}</div>}
          <div className="stat-hint">Configured examinations</div>
        </div>

        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Total Students</span>
            <span className="kpi-icon-pill kpi-violet" aria-hidden="true">
              <GraduationCap size={17} />
            </span>
          </div>
          {loading ? <div className="skeleton-bar" /> : <div className="stat-value mono">{totalStudents}</div>}
          <div className="stat-hint">Tracked student profiles</div>
        </div>

        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Submitted Sheets</span>
            <span className="kpi-icon-pill kpi-cyan" aria-hidden="true">
              <Upload size={17} />
            </span>
          </div>
          {loading ? <div className="skeleton-bar" /> : <div className="stat-value mono">{submissions.length}</div>}
          <div className="stat-hint">Uploaded OMR / PDFs</div>
        </div>

        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Evaluated Papers</span>
            <span className="kpi-icon-pill kpi-emerald" aria-hidden="true">
              <ClipboardCheck size={17} />
            </span>
          </div>
          {loading ? (
            <div className="skeleton-bar" />
          ) : (
            <div className="stat-value mono" style={{ color: "var(--emerald)" }}>
              {finalized.length}
              <span style={{ fontSize: "0.78rem", color: "var(--text-secondary)", fontWeight: 500 }}>
                {" "}
                / {evaluations.length} runs
              </span>
            </div>
          )}
          <div className="stat-hint">Finalized of total runs</div>
        </div>

        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Pending Reviews</span>
            <span className="kpi-icon-pill kpi-amber" aria-hidden="true">
              <FileWarning size={17} />
            </span>
          </div>
          {loading ? (
            <div className="skeleton-bar" />
          ) : (
            <div className="stat-value mono" style={{ color: needsAttention.length > 0 ? "var(--warning)" : "var(--text)" }}>
              {needsAttention.length}
            </div>
          )}
          <div className="stat-hint">Manual / identity queue</div>
        </div>

        <div className="stat-card">
          <div className="stat-top">
            <span className="stat-label">Average Score</span>
            <span className="kpi-icon-pill kpi-blue" aria-hidden="true">
              <TrendingUp size={17} />
            </span>
          </div>
          {loading ? (
            <div className="skeleton-bar" />
          ) : (
            <div className="stat-value mono">{averageAccuracy !== null ? `${averageAccuracy.toFixed(1)}%` : "—"}</div>
          )}
          <div className="stat-hint">Mean student accuracy</div>
        </div>
      </div>

      <div className="grid-2" style={{ marginBottom: 4 }}>
        <div className="card card-accent">
          <div className="card-header">
            <h3 className="card-title">
              <Activity size={17} aria-hidden="true" /> Submission Pipeline Analytics
            </h3>
            <span className="badge badge-slate">
              {hoveredStatus
                ? hoveredStatus
                : `${submissions.length} sheet${submissions.length === 1 ? "" : "s"}`}
            </span>
          </div>
          <div className="chart-legend" aria-label="Pipeline legend">
            {statusBreakdown.map((item) => (
              <span key={item.key} className="chart-legend-item">
                <span className="legend-dot" style={{ background: item.color }} aria-hidden="true" />
                <span>{item.label}</span>
              </span>
            ))}
          </div>
          {submissions.length === 0 ? (
            <p style={{ color: "var(--text-secondary)", fontSize: "0.86rem", margin: 0 }}>
              No submissions recorded yet. Upload answer sheets to see live pipeline analytics.
            </p>
          ) : (
            <div className="chart-list">
              {statusBreakdown.map((item) => {
                const pct = submissions.length > 0 ? (item.count / submissions.length) * 100 : 0;
                return (
                  <div
                    key={item.key}
                    className="chart-row"
                    title={`${item.label}: ${item.count} sheets (${pct.toFixed(1)}%)`}
                    onMouseEnter={() => setHoveredStatus(`${item.label}: ${item.count} (${pct.toFixed(1)}%)`)}
                    onMouseLeave={() => setHoveredStatus(null)}
                  >
                    <div className="chart-row-meta">
                      <span className="chart-row-label">{item.label}</span>
                      <span className="mono" style={{ color: "var(--text-secondary)" }}>
                        {item.count} ({pct.toFixed(0)}%)
                      </span>
                    </div>
                    <div className="chart-bar-track">
                      <div className="chart-bar-fill" style={{ width: `${pct}%`, background: item.color }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="card card-accent">
          <div className="card-header">
            <h3 className="card-title">
              <BarChart3 size={17} aria-hidden="true" /> Average Accuracy by Examination
            </h3>
            <span className="badge badge-blue">{perExamStats.length} active</span>
          </div>
          <div className="chart-legend" aria-label="Accuracy thresholds legend">
            <span className="chart-legend-item">
              <span className="legend-dot" style={{ background: "#16a34a" }} aria-hidden="true" />
              <span>60%+ High</span>
            </span>
            <span className="chart-legend-item">
              <span className="legend-dot" style={{ background: "#4f46e5" }} aria-hidden="true" />
              <span>35–59% Moderate</span>
            </span>
            <span className="chart-legend-item">
              <span className="legend-dot" style={{ background: "#d97706" }} aria-hidden="true" />
              <span>&lt;35% Review</span>
            </span>
          </div>
          {perExamStats.length === 0 ? (
            <p style={{ color: "var(--text-secondary)", fontSize: "0.86rem", margin: 0 }}>
              No scored evaluations yet. Scores appear automatically after OMR evaluation.
            </p>
          ) : (
            <div className="chart-list">
              {perExamStats.slice(0, 6).map((item) => (
                <div
                  key={item.examId}
                  className="chart-row"
                  title={`${item.examName}: ${item.avgPct.toFixed(1)}% average across ${item.count} sheet(s)`}
                >
                  <div className="chart-row-meta">
                    <span className="chart-row-label" title={item.examName}>
                      {item.examName} ({item.count})
                    </span>
                    <span className="mono" style={{ fontWeight: 700 }}>
                      {item.avgPct.toFixed(1)}%
                    </span>
                  </div>
                  <div className="chart-bar-track">
                    <div
                      className="chart-bar-fill"
                      style={{
                        width: `${Math.min(100, Math.max(0, item.avgPct))}%`,
                        background: item.avgPct >= 60 ? "#16a34a" : item.avgPct >= 35 ? "#4f46e5" : "#d97706",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <FileWarning size={17} aria-hidden="true" /> Pending Confirmations &amp; Manual Reviews
            </h3>
          </div>
          {needsAttention.length === 0 ? (
            <p style={{ color: "var(--text-secondary)", fontSize: "0.86rem", margin: 0 }}>
              No submissions currently require review.
            </p>
          ) : (
            <>
              <div className="table-wrap desktop-table-only">
                <table>
                  <thead>
                    <tr>
                      <th>Student</th>
                      <th>Exam</th>
                      <th>Status</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {needsAttention.slice(0, 8).map((s) => (
                      <tr key={s.id}>
                        <td>
                          <div>
                            <strong>{s.student_name || "Unknown"}</strong>
                          </div>
                          <div className="mono" style={{ color: "var(--text-secondary)" }}>
                            {s.roll_number}
                          </div>
                        </td>
                        <td>
                          {s.exam_name} (Set {s.set_code})
                        </td>
                        <td>
                          <StatusBadge status={s.submission_status} />
                        </td>
                        <td>
                          <Link to={`/workspace/${s.uploaded_document_id}`} className="btn btn-sm btn-warning">
                            Review
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mobile-cards-only">
                {needsAttention.slice(0, 8).map((s) => (
                  <div key={s.id} className="mobile-data-card">
                    <div className="mobile-card-top">
                      <div>
                        <strong>{s.student_name || "Unknown"}</strong>
                        <div className="mono" style={{ color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                          {s.roll_number}
                        </div>
                      </div>
                      <StatusBadge status={s.submission_status} />
                    </div>
                    <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
                      {s.exam_name} (Set {s.set_code})
                    </div>
                    <div className="mobile-card-actions">
                      <Link to={`/workspace/${s.uploaded_document_id}`} className="btn btn-sm btn-warning btn-full-sm">
                        Review Sheet
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <CheckCircle2 size={17} aria-hidden="true" /> Recent Evaluations
            </h3>
            <Link to="/exams" className="btn btn-sm btn-info">
              <BookOpen size={14} aria-hidden="true" /> Exams
            </Link>
          </div>
          {evaluations.length === 0 ? (
            <p style={{ color: "var(--text-secondary)", fontSize: "0.86rem", margin: 0 }}>
              No evaluations generated yet.
            </p>
          ) : (
            <>
              <div className="table-wrap desktop-table-only">
                <table>
                  <thead>
                    <tr>
                      <th>Student</th>
                      <th>Score</th>
                      <th>Status</th>
                      <th>Workspace</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evaluations.slice(0, 8).map((ev) => (
                      <tr key={ev.id}>
                        <td>
                          <div>
                            <strong>{ev.student_name}</strong>
                          </div>
                          <div style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>{ev.exam_name}</div>
                        </td>
                        <td className="mono">
                          {ev.total_marks} / {ev.maximum_marks}
                        </td>
                        <td>
                          <StatusBadge status={ev.status} />
                        </td>
                        <td>
                          <Link to={`/workspace/${ev.document_id}`} className="btn btn-sm btn-info">
                            Open
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mobile-cards-only">
                {evaluations.slice(0, 8).map((ev) => (
                  <div key={ev.id} className="mobile-data-card">
                    <div className="mobile-card-top">
                      <div>
                        <strong>{ev.student_name}</strong>
                        <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>{ev.exam_name}</div>
                      </div>
                      <StatusBadge status={ev.status} />
                    </div>
                    <div className="mobile-card-kv">
                      <div>
                        <div className="mobile-kv-label">Score</div>
                        <div className="mono">
                          <strong>
                            {ev.total_marks} / {ev.maximum_marks}
                          </strong>
                        </div>
                      </div>
                      <div>
                        <div className="mobile-kv-label">Accuracy</div>
                        <div className="mono">{ev.accuracy_percentage}%</div>
                      </div>
                    </div>
                    <div className="mobile-card-actions">
                      <Link to={`/workspace/${ev.document_id}`} className="btn btn-sm btn-info btn-full-sm">
                        Open Workspace
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
