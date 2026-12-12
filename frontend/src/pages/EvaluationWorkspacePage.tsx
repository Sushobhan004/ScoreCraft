import React, { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { Check, ChevronLeft, ChevronRight, Download, FileCheck2, Play, ZoomIn, ZoomOut } from "lucide-react";
import { ApiRequestError, apiRequest } from "../api/client";
import { ReauthModal } from "../components/ReauthModal";
import { StatusBadge } from "../components/StatusBadge";
import type {
  AnswerKeyVersion,
  DocumentPageInfo,
  EvaluationItem,
  EvaluationSummary,
  RecognizedAnswer,
  StudentSubmission,
} from "../types/api";

export const EvaluationWorkspacePage: React.FC = () => {
  const { documentId } = useParams<{ documentId: string }>();
  const [docInfo, setDocInfo] = useState<{
    id: string;
    exam_id: string | null;
    exam_name: string | null;
    set_code: string | null;
    template_name?: string;
    status: string;
    error_code?: string;
    error_message?: string;
    student_submission_id: string | null;
    identity_confirmed: boolean;
  } | null>(null);
  const [showOverlay, setShowOverlay] = useState(true);
  const [submission, setSubmission] = useState<StudentSubmission | null>(null);
  const [pages, setPages] = useState<DocumentPageInfo[]>([]);
  const [answers, setAnswers] = useState<RecognizedAnswer[]>([]);
  const [officialKey, setOfficialKey] = useState<AnswerKeyVersion | null>(null);
  const [evaluation, setEvaluation] = useState<EvaluationSummary | null>(null);
  const [evalItems, setEvalItems] = useState<EvaluationItem[]>([]);

  const [currentPage, setCurrentPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [selectedQ, setSelectedQ] = useState<number | null>(null);
  const [editOptions, setEditOptions] = useState<string[]>([]);
  const [correctionReason, setCorrectionReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reauthOpen, setReauthOpen] = useState(false);
  const [processingOcr, setProcessingOcr] = useState(false);
  const [multiMarksAsWrong, setMultiMarksAsWrong] = useState(true);
  const [reviewFilter, setReviewFilter] = useState<"ALL" | "NEEDS_REVIEW">("ALL");
  const [mobilePanel, setMobilePanel] = useState<"ALL" | "SHEET" | "REVIEW" | "KEY">("ALL");

  const loadWorkspace = async () => {
    if (!documentId) return;
    setError("");
    const d = await apiRequest<NonNullable<typeof docInfo>>(`/documents/${documentId}`);
    setDocInfo(d);
    const [pList, aList, evalList] = await Promise.all([
      apiRequest<DocumentPageInfo[]>(`/documents/${documentId}/pages`),
      apiRequest<RecognizedAnswer[]>(`/documents/${documentId}/answers`),
      apiRequest<EvaluationSummary[]>("/evaluations"),
    ]);
    setPages(pList);
    setAnswers(aList);
    if (aList.length > 0 && selectedQ === null) {
      const firstNeeds = aList.find((a) => a.review_status === "NEEDS_REVIEW" || a.review_status === "INVALID_QUESTION");
      const pick = firstNeeds || aList[0];
      setSelectedQ(pick.question_number);
      setEditOptions(pick.extracted_options);
      setCurrentPage(pick.source_page);
    }

    if (d.student_submission_id) {
      const sub = await apiRequest<StudentSubmission>(`/submissions/${d.student_submission_id}/status`);
      setSubmission(sub);
    }
    if (d.exam_id && d.set_code) {
      apiRequest<AnswerKeyVersion>(`/exams/${d.exam_id}/published-answer-key?set_code=${d.set_code}`)
        .then(setOfficialKey)
        .catch(() => setOfficialKey(null));
    }

    const foundEval = evalList.find((ev) => ev.document_id === documentId);
    if (foundEval) {
      setEvaluation(foundEval);
      const items = await apiRequest<EvaluationItem[]>(`/evaluations/${foundEval.id}/items`);
      setEvalItems(items);
    }
  };

  useEffect(() => {
    loadWorkspace().catch((err) => setError(err instanceof Error ? err.message : "Failed to load workspace"));
  }, [documentId]);

  const activeAnswer = answers.find((a) => a.question_number === selectedQ) || null;
  const activePageObj = pages.find((p) => p.page_number === currentPage) || pages[0];

  const handleSelectQuestion = (ra: RecognizedAnswer) => {
    setSelectedQ(ra.question_number);
    setEditOptions(ra.extracted_options);
    setCurrentPage(ra.source_page);
  };

  const visibleAnswers = useMemo(() => {
    if (reviewFilter === "NEEDS_REVIEW") {
      return answers.filter((a) => a.review_status === "NEEDS_REVIEW" || a.review_status === "INVALID_QUESTION");
    }
    return answers;
  }, [answers, reviewFilter]);

  const stepQuestion = (delta: number) => {
    if (answers.length === 0) return;
    const idx = answers.findIndex((a) => a.question_number === selectedQ);
    const nextIdx = idx === -1 ? 0 : Math.min(answers.length - 1, Math.max(0, idx + delta));
    handleSelectQuestion(answers[nextIdx]);
  };

  const toggleOption = (opt: string) => {
    setEditOptions((prev) => (prev.includes(opt) ? prev.filter((x) => x !== opt) : [...prev, opt].sort()));
  };

  const handleSaveCorrection = async () => {
    if (!documentId || selectedQ === null) return;
    setError("");
    setNotice("");
    try {
      await apiRequest(`/documents/${documentId}/answers/${selectedQ}`, {
        method: "PATCH",
        body: JSON.stringify({
          corrected_options: editOptions,
          confirm_blank: editOptions.length === 0,
          correction_reason: correctionReason || "Verified against cropped answer sheet image",
        }),
      });
      setCorrectionReason("");
      setNotice(`Question ${selectedQ} updated and recorded in audit trail.`);
      await loadWorkspace();
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "REAUTHENTICATION_REQUIRED") {
        setReauthOpen(true);
      } else {
        setError(err instanceof Error ? err.message : "Correction failed");
      }
    }
  };

  const handleConfirmIdentity = async () => {
    if (!submission) return;
    try {
      await apiRequest(`/submissions/${submission.id}/confirm-identity`, {
        method: "POST",
        body: JSON.stringify({
          full_name: submission.student_name,
          roll_number: submission.roll_number,
        }),
      });
      setNotice("Student identity confirmed.");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Identity confirmation failed");
    }
  };

  const handleEvaluate = async () => {
    if (!documentId) return;
    setError("");
    setNotice("");
    try {
      const ev = await apiRequest<EvaluationSummary>("/evaluations", {
        method: "POST",
        body: JSON.stringify({ document_id: documentId }),
      });
      setEvaluation(ev);
      const items = await apiRequest<EvaluationItem[]>(`/evaluations/${ev.id}/items`);
      setEvalItems(items);
      setNotice(`Evaluation computed: ${ev.total_marks} / ${ev.maximum_marks}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation failed");
    }
  };

  const handleFinalize = async () => {
    if (!evaluation) return;
    setError("");
    setNotice("");
    try {
      const fin = await apiRequest<EvaluationSummary>(`/evaluations/${evaluation.id}/finalize`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setEvaluation(fin);
      setNotice(`Evaluation finalized (Serial #${fin.serial_number}). Register updated & admin notified.`);
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Finalization failed");
    }
  };

  const handleProcessSheet = async () => {
    if (!documentId || processingOcr) return;
    setProcessingOcr(true);
    setError("");
    setNotice("");
    try {
      await apiRequest(`/documents/${documentId}/process`, {
        method: "POST",
        body: JSON.stringify({ multiple_marks_as_wrong: multiMarksAsWrong }),
      });
      await loadWorkspace();
      setNotice("OCR recognition completed.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "OCR processing failed");
    } finally {
      setProcessingOcr(false);
    }
  };

  const confPct = activeAnswer ? Math.round(activeAnswer.calibrated_confidence * 100) : 0;
  const activeEvalItem = evalItems.find((it) => it.question_number === selectedQ);

  const getInspectorStateClass = (): string => {
    if (!activeAnswer) return "";
    if (activeAnswer.detection_status === "MULTIPLE_MARKS") return "state-multi";
    if (activeAnswer.is_blank || activeAnswer.detection_status === "BLANK") return "state-blank";
    if (activeAnswer.detection_status === "UNCERTAIN" || activeAnswer.review_status === "NEEDS_REVIEW") return "state-uncertain";
    if (activeEvalItem?.result_status === "CORRECT") return "state-correct";
    if (activeEvalItem?.result_status === "INCORRECT" || activeAnswer.review_status === "INVALID_QUESTION") return "state-incorrect";
    return "state-correct";
  };

  const getOverlayStroke = (ra: RecognizedAnswer, isSel: boolean): string => {
    if (isSel) return "#4f46e5";
    const ev = evalItems.find((it) => it.question_number === ra.question_number);
    if (ev?.result_status === "CORRECT") return "#16a34a";
    if (ev?.result_status === "INCORRECT" || ra.detection_status === "INVALID_REGION" || ra.review_status === "INVALID_QUESTION") {
      return "#dc2626";
    }
    if (ra.detection_status === "MULTIPLE_MARKS") return "#d97706";
    if (ra.detection_status === "UNCERTAIN" || ra.review_required || ra.review_status === "NEEDS_REVIEW") return "#ea580c";
    if (ra.is_blank || ra.detection_status === "BLANK") return "#64748b";
    return "#16a34a";
  };

  return (
    <div>
      <ReauthModal open={reauthOpen} onClose={() => setReauthOpen(false)} onConfirmed={() => setReauthOpen(false)} />

      <div className="page-header">
        <div>
          <h2>Three-Panel Evaluation Workspace</h2>
          <span className="page-subtitle">
            {docInfo?.exam_name || "Unassigned Exam"} | Set {docInfo?.set_code || "N/A"} | Template:{" "}
            <span className="mono">{docInfo?.template_name || "AUTO"}</span> | Status:{" "}
            <StatusBadge status={docInfo?.status || "UPLOADED"} />
          </span>
        </div>

        <div className="header-actions">
          <label className="checkbox-row" style={{ marginBottom: 0, marginRight: 4, fontSize: "0.8rem" }}>
            <input type="checkbox" checked={multiMarksAsWrong} onChange={(e) => setMultiMarksAsWrong(e.target.checked)} />
            <span>Multi-mark = Wrong</span>
          </label>
          <button type="button" className="btn btn-indigo btn-sm" onClick={handleProcessSheet} disabled={processingOcr}>
            <Play size={14} aria-hidden="true" /> {processingOcr ? "Running OCR..." : "Run OCR"}
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={handleEvaluate}>
            <FileCheck2 size={14} aria-hidden="true" /> Evaluate
          </button>
          {evaluation && evaluation.status === "DRAFT" && (
            <button type="button" className="btn btn-success btn-sm" onClick={handleFinalize}>
              <Check size={14} aria-hidden="true" /> Finalize Result
            </button>
          )}
          {evaluation && (
            <>
              <a className="btn btn-pdf btn-sm" href={`/api/v1/evaluations/${evaluation.id}/report.pdf`}>
                <Download size={14} aria-hidden="true" /> PDF Report
              </a>
              <a className="btn btn-excel btn-sm" href={`/api/v1/evaluations/${evaluation.id}/report.xlsx`}>
                <Download size={14} aria-hidden="true" /> Excel Report
              </a>
            </>
          )}
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-success">{notice}</div>}
      {docInfo?.error_message && (
        <div className="alert alert-error">
          <strong>Processing Error {docInfo.error_code ? `(${docInfo.error_code})` : ""}:</strong> {docInfo.error_message}
        </div>
      )}

      {submission && !submission.identity_confirmed && (
        <div
          className="alert alert-warning"
          style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}
        >
          <span>
            <strong>Student Identity Unconfirmed:</strong> {submission.student_name} (Roll: {submission.roll_number}). Confirm before scoring.
          </span>
          <button type="button" className="btn btn-sm btn-primary" onClick={handleConfirmIdentity}>
            Confirm Identity
          </button>
        </div>
      )}

      {evaluation && (
        <div className="grid-4" style={{ marginBottom: 16 }}>
          <div className="stat-card">
            <div className="stat-label">Total Score &amp; Percentage</div>
            <div className="stat-value mono">
              {evaluation.total_marks} / {evaluation.maximum_marks} (
              {Number(evaluation.maximum_marks) > 0
                ? `${((Number(evaluation.total_marks) / Number(evaluation.maximum_marks)) * 100).toFixed(1)}%`
                : "0.0%"}
              )
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Correct / Wrong / Blank</div>
            <div className="stat-value mono">
              {evaluation.correct_count} / {evaluation.incorrect_count} / {evaluation.unanswered_count}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Accuracy</div>
            <div className="stat-value mono">{evaluation.accuracy_percentage}%</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Evaluation Status</div>
            <div className="stat-value">
              <StatusBadge
                status={evaluation.status}
                label={`${evaluation.status}${evaluation.serial_number ? ` (#${evaluation.serial_number})` : ""}`}
              />
            </div>
          </div>
        </div>
      )}

      {/* Mobile / Small Tablet Panel Switcher */}
      <div className="workspace-mobile-tabs" role="tablist" aria-label="Workspace Sections">
        {[
          { key: "ALL", label: "All Panels" },
          { key: "SHEET", label: "Sheet Preview" },
          { key: "REVIEW", label: `Questions (${answers.length})` },
          { key: "KEY", label: "Answer Key" },
        ].map((tab) => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={mobilePanel === tab.key}
            className={`btn btn-sm ${mobilePanel === tab.key ? "btn-primary" : "btn-info"}`}
            onClick={() => setMobilePanel(tab.key as typeof mobilePanel)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="workspace-3col">
        {/* LEFT PANEL: Published Official Answer Key */}
        <div
          className={`card panel-scroll workspace-key-col ${
            mobilePanel !== "ALL" && mobilePanel !== "KEY" ? "workspace-col-hidden-mobile" : ""
          }`}
        >
          <h3 className="card-title" style={{ marginBottom: 10 }}>
            Official Answer Key {officialKey ? `(Set ${officialKey.set_code} v${officialKey.version_number})` : ""}
          </h3>
          {!officialKey ? (
            <p style={{ fontSize: "0.84rem", color: "var(--text-muted)", margin: 0 }}>
              Published answer key unavailable or restricted until evaluation finalization.
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Q#</th>
                    <th>Accepted</th>
                    <th>Flags</th>
                  </tr>
                </thead>
                <tbody>
                  {officialKey.questions.map((kq) => (
                    <tr
                      key={kq.question_number}
                      style={{
                        background: selectedQ === kq.question_number ? "var(--indigo-bg)" : undefined,
                        cursor: "pointer",
                      }}
                      onClick={() => {
                        const found = answers.find((a) => a.question_number === kq.question_number);
                        if (found) handleSelectQuestion(found);
                      }}
                    >
                      <td className="mono">{kq.question_number}</td>
                      <td className="mono">{kq.accepted_answer_sets.map((s) => s.join("+")).join(" / ")}</td>
                      <td>
                        {kq.is_dropped && <StatusBadge status="PENDING" label="Dropped" variantOverride="amber" />}
                        {kq.is_bonus && <StatusBadge status="PARSED" label="Bonus" variantOverride="blue" />}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* MIDDLE PANEL: Uploaded Answer Sheet Viewer + Crop Inspector */}
        <div className={`card ${mobilePanel !== "ALL" && mobilePanel !== "SHEET" ? "workspace-col-hidden-mobile" : ""}`}>
          <div className="card-header">
            <h3 className="card-title">Answer Sheet Viewer</h3>
            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
              <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: "0.78rem", color: "var(--text-muted)", marginRight: 4 }}>
                <input type="checkbox" checked={showOverlay} onChange={(e) => setShowOverlay(e.target.checked)} />
                Regions
              </label>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))}
                aria-label="Zoom out answer sheet"
              >
                <ZoomOut size={14} aria-hidden="true" />
              </button>
              <span className="mono">{Math.round(zoom * 100)}%</span>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setZoom((z) => Math.min(2.0, z + 0.25))}
                aria-label="Zoom in answer sheet"
              >
                <ZoomIn size={14} aria-hidden="true" />
              </button>
              {pages.map((p) => (
                <button
                  key={p.page_number}
                  type="button"
                  className={`btn btn-sm ${currentPage === p.page_number ? "btn-primary" : "btn-info"}`}
                  onClick={() => setCurrentPage(p.page_number)}
                >
                  P{p.page_number}
                </button>
              ))}
            </div>
          </div>

          {activeAnswer && (
            <div
              style={{
                marginBottom: 12,
                padding: 10,
                background: "var(--surface-muted)",
                border: "1px solid var(--border-light)",
                borderRadius: 8,
              }}
            >
              <div style={{ fontSize: "0.78rem", fontWeight: 600, color: "var(--text-muted)", marginBottom: 6 }}>
                Original Image Crop — Question {activeAnswer.question_number}
              </div>
              <img
                src={activeAnswer.crop_url}
                alt={`Crop Q${activeAnswer.question_number}`}
                style={{ maxWidth: "100%", maxHeight: 130, borderRadius: 4, border: "1px solid var(--border)" }}
              />
            </div>
          )}

          <div className="viewer-frame">
            {activePageObj ? (
              <div style={{ position: "relative", width: `${zoom * 100}%`, display: "inline-block" }}>
                <img src={activePageObj.image_url} alt={`Page ${activePageObj.page_number}`} style={{ width: "100%", display: "block" }} />
                {showOverlay && (
                  <svg
                    viewBox={`0 0 ${activePageObj.width || 1000} ${activePageObj.height || 1400}`}
                    style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}
                  >
                    {answers
                      .filter((ra) => ra.source_page === activePageObj.page_number && ra.bounding_box && ra.bounding_box.w > 0)
                      .map((ra) => {
                        const bb = ra.bounding_box;
                        const isSel = selectedQ === ra.question_number;
                        const stroke = getOverlayStroke(ra, isSel);
                        return (
                          <g
                            key={ra.id}
                            style={{ pointerEvents: "all", cursor: "pointer" }}
                            onClick={() => handleSelectQuestion(ra)}
                          >
                            <rect
                              x={bb.x}
                              y={bb.y}
                              width={bb.w}
                              height={bb.h}
                              fill={isSel ? "rgba(37, 99, 235, 0.14)" : "rgba(15, 23, 42, 0.03)"}
                              stroke={stroke}
                              strokeWidth={isSel ? 5 : 2.5}
                              rx={6}
                            />
                            <text
                              x={Math.max(4, bb.x + 6)}
                              y={Math.max(18, bb.y + 18)}
                              fill={stroke}
                              fontSize="16"
                              fontWeight="bold"
                            >
                              Q{ra.question_number}: {ra.detection_status || ra.extracted_options.join(",") || "BLANK"}
                            </text>
                          </g>
                        );
                      })}
                  </svg>
                )}
              </div>
            ) : (
              <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)" }}>
                No rendered pages yet. Click &ldquo;Run OCR&rdquo;.
              </div>
            )}
          </div>
        </div>

        {/* RIGHT PANEL: Detected Answers & Correction Controls */}
        <div
          className={`card panel-scroll ${
            mobilePanel !== "ALL" && mobilePanel !== "REVIEW" ? "workspace-col-hidden-mobile" : ""
          }`}
        >
          <div className="card-header" style={{ marginBottom: 10 }}>
            <h3 className="card-title">Detected Answers &amp; Review</h3>
            {answers.length > 0 && (
              <div style={{ display: "flex", gap: 4 }}>
                <button type="button" className="btn btn-sm" onClick={() => stepQuestion(-1)} aria-label="Previous question">
                  <ChevronLeft size={14} aria-hidden="true" /> Prev
                </button>
                <button type="button" className="btn btn-sm" onClick={() => stepQuestion(1)} aria-label="Next question">
                  Next <ChevronRight size={14} aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          {answers.length > 0 && (
            <>
              <div style={{ display: "flex", gap: 6, marginBottom: 8, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className={`btn btn-sm ${reviewFilter === "ALL" ? "btn-primary" : ""}`}
                  onClick={() => setReviewFilter("ALL")}
                >
                  All ({answers.length})
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${reviewFilter === "NEEDS_REVIEW" ? "btn-primary" : "btn-warning"}`}
                  onClick={() => setReviewFilter("NEEDS_REVIEW")}
                >
                  Needs Review ({answers.filter((a) => a.review_status === "NEEDS_REVIEW" || a.review_status === "INVALID_QUESTION").length})
                </button>
              </div>

              <div className="state-legend" aria-label="Detection states legend">
                <StatusBadge status="CORRECT" label="Correct" />
                <StatusBadge status="INCORRECT" label="Incorrect" />
                <StatusBadge status="MULTIPLE_MARKS" label="Multi-Mark" />
                <StatusBadge status="UNCERTAIN" label="Uncertain" />
                <StatusBadge status="BLANK" label="Blank" />
              </div>

              <div className="q-nav-grid" aria-label="Question navigator">
                {visibleAnswers.map((ra) => {
                  const isSel = selectedQ === ra.question_number;
                  const cls = isSel
                    ? "btn-primary"
                    : ra.review_status === "INVALID_QUESTION"
                      ? "btn-danger"
                      : ra.review_status === "NEEDS_REVIEW"
                        ? "btn-warning"
                        : "btn-pill";
                  return (
                    <button
                      key={ra.id}
                      type="button"
                      className={`btn btn-sm ${cls}`}
                      onClick={() => handleSelectQuestion(ra)}
                    >
                      Q{ra.question_number}
                    </button>
                  );
                })}
              </div>
            </>
          )}

          {activeAnswer && (
            <div className={`question-inspector ${getInspectorStateClass()}`}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <strong>Question {activeAnswer.question_number}</strong>
                <StatusBadge status={activeAnswer.review_status} />
              </div>

              <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginBottom: 8 }}>
                Detected: <StatusBadge status={activeAnswer.detection_status || (activeAnswer.is_blank ? "PENDING" : "PARSED")} label={activeAnswer.detection_status || (activeAnswer.is_blank ? "BLANK" : activeAnswer.extracted_options.join(", "))} />{" "}
                <StatusBadge status={activeAnswer.confidence_tier || "LOW"} />
                <div style={{ marginTop: 6 }}>
                  Method: <span className="mono">{activeAnswer.recognition_method}</span>
                </div>
                {activeAnswer.anomaly_flags.length > 0 && (
                  <div style={{ color: "var(--amber)", marginTop: 4, fontWeight: 600 }}>
                    Flags: {activeAnswer.anomaly_flags.join(", ")}
                  </div>
                )}
              </div>

              <div style={{ marginBottom: 10 }}>
                <div className="progress-header">
                  <span>Detection Confidence</span>
                  <span className="mono">{confPct}%</span>
                </div>
                <div className="progress-track">
                  <div
                    className="progress-fill"
                    style={{
                      width: `${confPct}%`,
                      background: confPct >= 80 ? "#059669" : confPct >= 50 ? "#d97706" : "#dc2626",
                    }}
                  />
                </div>
              </div>

              <div style={{ display: "flex", gap: 6, marginBottom: 10, flexWrap: "wrap" }}>
                {["A", "B", "C", "D", "E"].map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    className={`btn btn-sm ${editOptions.includes(opt) ? "btn-primary" : "btn-pill"}`}
                    onClick={() => toggleOption(opt)}
                    aria-pressed={editOptions.includes(opt)}
                  >
                    {opt}
                  </button>
                ))}
                <button type="button" className="btn btn-sm btn-warning" onClick={() => setEditOptions([])}>
                  Blank
                </button>
              </div>

              <div className="field">
                <label htmlFor="audit-reason-input">Audit Correction Reason</label>
                <input
                  id="audit-reason-input"
                  className="input"
                  value={correctionReason}
                  onChange={(e) => setCorrectionReason(e.target.value)}
                  placeholder="Verified against original crop"
                />
              </div>
              <button type="button" className="btn btn-success btn-sm btn-full-sm" onClick={handleSaveCorrection}>
                Save / Confirm Q{activeAnswer.question_number}
              </button>
            </div>
          )}

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Q#</th>
                  <th>Detected</th>
                  <th>Conf</th>
                  <th>Review / Score</th>
                </tr>
              </thead>
              <tbody>
                {visibleAnswers.map((ra) => {
                  const scored = evalItems.find((it) => it.question_number === ra.question_number);
                  return (
                    <tr
                      key={ra.id}
                      onClick={() => handleSelectQuestion(ra)}
                      style={{
                        cursor: "pointer",
                        background: selectedQ === ra.question_number ? "var(--indigo-bg)" : undefined,
                      }}
                    >
                      <td className="mono">{ra.question_number}</td>
                      <td className="mono">
                        {ra.detection_status === "MULTIPLE_MARKS"
                          ? `${ra.extracted_options.join("+")} (MULTI)`
                          : ra.extracted_options.join(", ") || (ra.is_blank ? "BLANK" : "?")}
                      </td>
                      <td className="mono">{Math.round(ra.calibrated_confidence * 100)}%</td>
                      <td>
                        <StatusBadge
                          status={scored ? scored.result_status : ra.review_status}
                          label={scored ? `${scored.result_status} (${scored.awarded_marks})` : ra.review_status}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {evaluation && evaluation.revisions.length > 0 && (
            <div
              style={{
                marginTop: 14,
                padding: 10,
                background: "var(--surface-muted)",
                border: "1px solid var(--border-light)",
                borderRadius: 8,
              }}
            >
              <div style={{ fontSize: "0.8rem", fontWeight: 700, marginBottom: 6 }}>Revision Audit History</div>
              {evaluation.revisions.map((rev) => (
                <div key={rev.revision_number} style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginBottom: 4 }}>
                  <span className="mono">Rev #{rev.revision_number}</span>: {rev.previous_total_marks} &rarr;{" "}
                  <strong>{rev.new_total_marks}</strong> ({rev.correction_reason}) — {rev.corrected_by || "system"}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
