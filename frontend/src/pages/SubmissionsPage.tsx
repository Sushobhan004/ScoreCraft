import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Download, FileSpreadsheet, FileUp, Layers, RefreshCw, Search, UserCheck } from "lucide-react";
import { apiRequest, apiUploadWithProgress } from "../api/client";
import { FileDropZone } from "../components/FileDropZone";
import { StatusBadge } from "../components/StatusBadge";
import type { Exam, SheetTemplateOption, StudentSubmission } from "../types/api";

interface BatchItemRow {
  file: File;
  full_name: string;
  roll_number: string;
  institution: string;
  class_or_semester: string;
  email: string;
  exam_set_id: string;
}

const PAGE_SIZE = 10;

export const SubmissionsPage: React.FC = () => {
  const [mode, setMode] = useState<"INDIVIDUAL" | "BATCH">("INDIVIDUAL");
  const [exams, setExams] = useState<Exam[]>([]);
  const [submissions, setSubmissions] = useState<StudentSubmission[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Individual form
  const [examId, setExamId] = useState("");
  const [setId, setSetId] = useState("");
  const [docType, setDocType] = useState("PRINTED_SHEET");
  const [templateName, setTemplateName] = useState("AUTO");
  const [templates, setTemplates] = useState<SheetTemplateOption[]>([]);
  const [fullName, setFullName] = useState("");
  const [rollNumber, setRollNumber] = useState("");
  const [institution, setInstitution] = useState("");
  const [classSem, setClassSem] = useState("");
  const [email, setEmail] = useState("");
  const [confirmNow, setConfirmNow] = useState(true);
  const [singleFiles, setSingleFiles] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);

  // Confirmation modal state
  const [confirmTarget, setConfirmTarget] = useState<StudentSubmission | null>(null);
  const [cfName, setCfName] = useState("");
  const [cfRoll, setCfRoll] = useState("");
  const [cfInst, setCfInst] = useState("");
  const [cfSetId, setCfSetId] = useState("");

  // Batch state
  const [batchItems, setBatchItems] = useState<BatchItemRow[]>([]);
  const [splitMergedPdf, setSplitMergedPdf] = useState<"auto" | "per_page" | "off">("auto");
  const [multiMarksAsWrong, setMultiMarksAsWrong] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [activeBatchStatus, setActiveBatchStatus] = useState<{
    batch_id: string;
    status: string;
    total_count: number;
    completed_count: number;
    pending_review_count: number;
    failed_count: number;
    excel_filename?: string;
    excel_download_url?: string | null;
    excel_headers?: string[];
    excel_rows?: Array<Array<string | number>>;
    batch_errors?: Array<{ filename?: string; page_label?: string; roll_number?: string; error_message: string }>;
    submissions: StudentSubmission[];
  } | null>(null);

  // Table search, filter, sort, pagination
  const [searchParams] = useSearchParams();
  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") || "");
  const [filterExamId, setFilterExamId] = useState("");
  const [filterStatus, setFilterStatus] = useState(() => searchParams.get("status") || "");
  const [sortOption, setSortOption] = useState<"NEWEST" | "SCORE_DESC" | "NAME_ASC" | "ROLL_ASC">("NEWEST");
  const [page, setPage] = useState(1);

  useEffect(() => {
    const qParam = searchParams.get("q");
    const statusParam = searchParams.get("status");
    if (qParam !== null) setSearchQuery(qParam);
    if (statusParam !== null) setFilterStatus(statusParam);
  }, [searchParams]);

  const loadData = async () => {
    const [exList, subList, tmplList] = await Promise.all([
      apiRequest<Exam[]>("/exams"),
      apiRequest<StudentSubmission[]>("/submissions"),
      apiRequest<SheetTemplateOption[]>("/documents/templates").catch(() => []),
    ]);
    setExams(exList);
    setSubmissions(subList);
    if (tmplList.length > 0) setTemplates(tmplList);
    if (exList.length > 0 && !examId) {
      setExamId(exList[0].id);
      if (exList[0].sets.length > 0) setSetId(exList[0].sets[0].id);
    }
  };

  useEffect(() => {
    loadData().catch(() => {});
  }, []);

  useEffect(() => {
    if (!activeBatchStatus) return;
    if (activeBatchStatus.status !== "QUEUED" && activeBatchStatus.status !== "PROCESSING") return;
    const batchId = activeBatchStatus.batch_id;
    const timer = window.setInterval(() => {
      apiRequest<NonNullable<typeof activeBatchStatus>>(`/admin/batches/${batchId}/status`)
        .then((nextStatus) => {
          setActiveBatchStatus(nextStatus);
          if (nextStatus.status !== "QUEUED" && nextStatus.status !== "PROCESSING") {
            loadData().catch(() => {});
          }
        })
        .catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [activeBatchStatus?.batch_id, activeBatchStatus?.status]);

  const currentExam = exams.find((e) => e.id === examId);

  const handleExamChange = (newId: string) => {
    setExamId(newId);
    const ex = exams.find((e) => e.id === newId);
    if (ex && ex.sets.length > 0) setSetId(ex.sets[0].id);
  };

  const handleIndividualSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const singleFile = singleFiles[0];
    if (!singleFile || !examId || !setId) {
      setError("Please select an answer sheet file before uploading.");
      return;
    }
    setError("");
    setNotice("");
    setSubmitting(true);
    setUploadProgress(5);
    try {
      const fd = new FormData();
      fd.append("exam_id", examId);
      fd.append("exam_set_id", setId);
      fd.append("document_type", docType);
      fd.append("template_name", templateName);
      fd.append("multiple_marks_as_wrong", multiMarksAsWrong ? "true" : "false");
      fd.append("full_name", fullName);
      fd.append("roll_number", rollNumber);
      fd.append("institution", institution);
      fd.append("class_or_semester", classSem);
      fd.append("email", email);
      fd.append("identity_confirmed", confirmNow ? "true" : "false");
      fd.append("file", singleFile);

      const created = await apiUploadWithProgress<StudentSubmission>("/submissions", fd, (pct) => setUploadProgress(pct));
      setNotice(
        created.total_marks
          ? `Submission ${created.roll_number} scored: ${created.total_marks} (${created.submission_status}).`
          : `Submission ${created.id} processed (status: ${created.submission_status}).`
      );
      setFullName("");
      setRollNumber("");
      setSingleFiles([]);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Submission failed");
    } finally {
      setSubmitting(false);
      setUploadProgress(null);
    }
  };

  const handleBatchFileChange = (files: File[]) => {
    const rows: BatchItemRow[] = files.map((file) => ({
      file,
      full_name: "",
      roll_number: "",
      institution: "",
      class_or_semester: "",
      email: "",
      exam_set_id: setId,
    }));
    setBatchItems(rows);
  };

  const handleBatchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!examId || batchItems.length === 0) return;
    setError("");
    setNotice("");
    setSubmitting(true);
    setUploadProgress(5);
    try {
      const fd = new FormData();
      fd.append("exam_id", examId);
      if (setId) fd.append("exam_set_id", setId);
      fd.append("document_type", docType);
      fd.append("template_name", templateName);
      fd.append("split_merged_pdf", splitMergedPdf);
      fd.append("multiple_marks_as_wrong", multiMarksAsWrong ? "true" : "false");
      fd.append("replace_existing", replaceExisting ? "true" : "false");
      const hasAnyManualOverride = batchItems.some(
        (it) => it.full_name.trim() || it.roll_number.trim() || it.institution.trim() || (it.exam_set_id && it.exam_set_id !== setId)
      );
      const manifest = hasAnyManualOverride
        ? batchItems.map((it) => ({
            full_name: it.full_name,
            roll_number: it.roll_number,
            institution: it.institution,
            class_or_semester: it.class_or_semester,
            email: it.email,
            exam_set_id: it.exam_set_id || setId,
            identity_confirmed: true,
          }))
        : [];
      fd.append("manifest", JSON.stringify(manifest));
      batchItems.forEach((it) => fd.append("files", it.file));

      const res = await apiUploadWithProgress<{ batch_id: string }>("/submissions/batch", fd, (pct) => setUploadProgress(pct));
      const bStatus = await apiRequest<typeof activeBatchStatus>(`/admin/batches/${res.batch_id}/status`);
      setActiveBatchStatus(bStatus);
      setNotice(`Batch executed once across ${bStatus?.total_count || 0} student page(s). Excel sheet generated cleanly.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Batch submission failed");
    } finally {
      setSubmitting(false);
      setUploadProgress(null);
    }
  };

  const openConfirmModal = (sub: StudentSubmission) => {
    const ocr = sub.ocr_extracted_metadata as Record<string, string>;
    setConfirmTarget(sub);
    setCfName((ocr?.full_name as string) || sub.student_name);
    setCfRoll((ocr?.roll_number as string) || sub.roll_number);
    setCfInst((ocr?.institution as string) || sub.institution);
    setCfSetId(sub.exam_set_id);
  };

  const handleConfirmIdentity = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!confirmTarget) return;
    try {
      await apiRequest(`/submissions/${confirmTarget.id}/confirm-identity`, {
        method: "POST",
        body: JSON.stringify({
          full_name: cfName,
          roll_number: cfRoll,
          institution: cfInst,
          exam_set_id: cfSetId,
        }),
      });
      setConfirmTarget(null);
      setNotice("Student identity verified and confirmed.");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Confirmation failed");
    }
  };

  const filteredSubmissions = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = submissions.filter((s) => {
      if (filterExamId && s.exam_id !== filterExamId) return false;
      if (filterStatus && s.submission_status !== filterStatus) return false;
      if (q) {
        const hay = `${s.student_name || ""} ${s.roll_number || ""} ${s.exam_name || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (sortOption === "SCORE_DESC") {
        return (Number(b.total_marks) || -Infinity) - (Number(a.total_marks) || -Infinity);
      }
      if (sortOption === "NAME_ASC") {
        return (a.student_name || "").localeCompare(b.student_name || "");
      }
      if (sortOption === "ROLL_ASC") {
        return (a.roll_number || "").localeCompare(b.roll_number || "");
      }
      return new Date(b.submitted_at).getTime() - new Date(a.submitted_at).getTime();
    });
    return list;
  }, [submissions, searchQuery, filterExamId, filterStatus, sortOption]);

  const totalPages = Math.max(1, Math.ceil(filteredSubmissions.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedSubmissions = useMemo(
    () => filteredSubmissions.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filteredSubmissions, safePage]
  );

  useEffect(() => {
    setPage(1);
  }, [searchQuery, filterExamId, filterStatus, sortOption]);

  const templateOptions =
    templates.length > 0
      ? templates
      : [
          { name: "AUTO", display_name: "Auto-Detect Template" },
          { name: "SINGLE_COL_OMR_4", display_name: "Single-Column 4-Option OMR (A-D)" },
          { name: "TWO_COL_OMR_4", display_name: "Two-Column 4-Option OMR (A-D)" },
          { name: "FIVE_OPT_OMR", display_name: "Single-Column 5-Option OMR (A-E)" },
          { name: "TAM_3COL_90", display_name: "Tamaulipas 3-Column 90-Question OMR (A-D)" },
          { name: "TAM_3COL_100", display_name: "Tamaulipas 3-Column 100-Question OMR (A-D)" },
          { name: "HANDWRITTEN_LIST", display_name: "Handwritten / Printed List (1 - A)" },
        ];

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Answer-Sheet Submissions (Individual &amp; Batch)</h2>
          <span className="page-subtitle">
            Upload scanned JPG/PNG or digital/merged PDF sheets, run OMR evaluation, and export batch Excel sheets.
          </span>
        </div>
        <div className="header-actions" role="tablist" aria-label="Upload Mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "INDIVIDUAL"}
            className={`btn ${mode === "INDIVIDUAL" ? "btn-primary" : "btn-info"}`}
            onClick={() => setMode("INDIVIDUAL")}
          >
            <FileUp size={15} aria-hidden="true" /> Individual Upload
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "BATCH"}
            className={`btn ${mode === "BATCH" ? "btn-primary" : "btn-info"}`}
            onClick={() => setMode("BATCH")}
          >
            <Layers size={15} aria-hidden="true" /> Batch Upload
          </button>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-success">{notice}</div>}
      {exams.length === 0 && (
        <div className="alert alert-warning" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
          <span>
            <strong>No examinations found.</strong> Create an examination and publish its official answer key before submitting student answer sheets.
          </span>
          <Link to="/exams" className="btn btn-sm btn-primary">
            Go to Exams &amp; Answer Keys
          </Link>
        </div>
      )}

      {confirmTarget && (
        <div
          className="modal-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setConfirmTarget(null);
          }}
        >
          <div className="modal-box" role="dialog" aria-modal="true" aria-labelledby="confirm-identity-title">
            <h3 id="confirm-identity-title" className="card-title" style={{ marginBottom: 8 }}>
              <UserCheck size={17} aria-hidden="true" /> Confirm Student Information
            </h3>
            <p style={{ fontSize: "0.83rem", color: "var(--text-muted)" }}>
              Verify student identity before evaluation. OCR extracted:{" "}
              <span className="mono">{JSON.stringify(confirmTarget.ocr_extracted_metadata)}</span>
            </p>
            <form onSubmit={handleConfirmIdentity}>
              <div className="field">
                <label htmlFor="cf-name">Full Name</label>
                <input id="cf-name" className="input" value={cfName} onChange={(e) => setCfName(e.target.value)} required />
              </div>
              <div className="field">
                <label htmlFor="cf-roll">Roll Number / Registration ID</label>
                <input id="cf-roll" className="input mono" value={cfRoll} onChange={(e) => setCfRoll(e.target.value)} required />
              </div>
              <div className="field">
                <label htmlFor="cf-inst">Institution</label>
                <input id="cf-inst" className="input" value={cfInst} onChange={(e) => setCfInst(e.target.value)} />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, flexWrap: "wrap" }}>
                <button type="button" className="btn" onClick={() => setConfirmTarget(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Confirm Identity
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {mode === "INDIVIDUAL" ? (
        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            Individual Student Submission
          </h3>
          <form onSubmit={handleIndividualSubmit}>
            <div className="grid-3">
              <div className="field">
                <label htmlFor="ind-exam">Examination *</label>
                <select id="ind-exam" className="select" value={examId} onChange={(e) => handleExamChange(e.target.value)} required>
                  {exams.map((ex) => (
                    <option key={ex.id} value={ex.id}>
                      {ex.name} ({ex.exam_date})
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="ind-set">Paper Set *</label>
                <select id="ind-set" className="select" value={setId} onChange={(e) => setSetId(e.target.value)} required>
                  {(currentExam?.sets || []).map((s) => (
                    <option key={s.id} value={s.id}>
                      Set {s.set_code}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="ind-type">Answer Sheet Type</label>
                <select id="ind-type" className="select" value={docType} onChange={(e) => setDocType(e.target.value)}>
                  <option value="PRINTED_SHEET">Printed / OMR Answer Sheet</option>
                  <option value="HANDWRITTEN_SHEET">Handwritten Answer List</option>
                  <option value="MIXED_SHEET">Mixed Sheet</option>
                </select>
              </div>
            </div>

            <div className="grid-3">
              <div className="field">
                <label htmlFor="ind-tmpl">Sheet Layout Template</label>
                <select id="ind-tmpl" className="select" value={templateName} onChange={(e) => setTemplateName(e.target.value)}>
                  {templateOptions.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.display_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="ind-name">Student Full Name *</label>
                <input id="ind-name" className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
              </div>
              <div className="field">
                <label htmlFor="ind-roll">Roll Number / Registration ID *</label>
                <input id="ind-roll" className="input mono" value={rollNumber} onChange={(e) => setRollNumber(e.target.value)} required />
              </div>
            </div>

            <div className="grid-3">
              <div className="field">
                <label htmlFor="ind-inst">College / Institution (optional)</label>
                <input id="ind-inst" className="input" value={institution} onChange={(e) => setInstitution(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="ind-sem">Class / Semester (optional)</label>
                <input id="ind-sem" className="input" value={classSem} onChange={(e) => setClassSem(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="ind-email">Student Email (optional)</label>
                <input id="ind-email" className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
            </div>

            <FileDropZone
              label="Answer Sheet (PDF / JPG / PNG, max 10 pages)"
              hint="Drag & drop or tap to pick PDF, JPG, or PNG (max 25 MB)"
              files={singleFiles}
              onFilesChange={setSingleFiles}
              disabled={submitting}
              progress={uploadProgress}
              progressLabel={uploadProgress !== null && uploadProgress >= 100 ? "Running OMR detection & evaluation..." : undefined}
              required
            />

            <label className="checkbox-row">
              <input type="checkbox" checked={confirmNow} onChange={(e) => setConfirmNow(e.target.checked)} />
              <span>Confirm student information is verified (uncheck to require confirmation after OCR scan)</span>
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={multiMarksAsWrong} onChange={(e) => setMultiMarksAsWrong(e.target.checked)} />
              <span>If more than 1 answer is selected on a question, mark it WRONG automatically</span>
            </label>

            <button type="submit" className="btn btn-primary btn-full-sm" disabled={submitting || singleFiles.length === 0}>
              <FileUp size={15} aria-hidden="true" /> {submitting ? "Uploading & Processing..." : "Upload Answer Sheet"}
            </button>
          </form>
        </div>
      ) : (
        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            Batch Student Submission
          </h3>
          <form onSubmit={handleBatchSubmit}>
            <div className="grid-4">
              <div className="field">
                <label htmlFor="bat-exam">Examination *</label>
                <select id="bat-exam" className="select" value={examId} onChange={(e) => handleExamChange(e.target.value)} required>
                  {exams.map((ex) => (
                    <option key={ex.id} value={ex.id}>
                      {ex.name} ({ex.exam_date})
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="bat-set">Default Paper Set</label>
                <select id="bat-set" className="select" value={setId} onChange={(e) => setSetId(e.target.value)}>
                  {(currentExam?.sets || []).map((s) => (
                    <option key={s.id} value={s.id}>
                      Set {s.set_code}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="bat-tmpl">Sheet Layout Template</label>
                <select id="bat-tmpl" className="select" value={templateName} onChange={(e) => setTemplateName(e.target.value)}>
                  {templateOptions.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.display_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="bat-split">Merged Multi-Page PDF Handling</label>
                <select
                  id="bat-split"
                  className="select"
                  value={splitMergedPdf}
                  onChange={(e) => setSplitMergedPdf(e.target.value as "auto" | "per_page" | "off")}
                >
                  <option value="auto">Auto-split multi-student merged PDF</option>
                  <option value="per_page">Split 1 student per page</option>
                  <option value="off">Keep each PDF as 1 student</option>
                </select>
              </div>
            </div>

            <FileDropZone
              label="Select PDF / Image File(s) — Any Page Count Supported"
              hint="Drag & drop multiple PDFs/scans or one merged multi-page PDF"
              multiple
              files={batchItems.map((it) => it.file)}
              onFilesChange={handleBatchFileChange}
              disabled={submitting}
              progress={uploadProgress}
              progressLabel={uploadProgress !== null && uploadProgress >= 100 ? "Processing all student pages & generating Excel..." : undefined}
            />

            {batchItems.length > 0 && (
              <div
                style={{
                  marginBottom: 14,
                  padding: 12,
                  borderRadius: 8,
                  background: "var(--surface-muted)",
                  border: "1px solid var(--border-light)",
                }}
              >
                <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  No manual entry needed — all pages and sheet details (Name, Roll/ID, Set, Institution, Class, Subject, Score) are automatically extracted into a dedicated Excel sheet.
                </div>
                <details style={{ marginTop: 8 }}>
                  <summary style={{ cursor: "pointer", fontSize: "0.82rem", color: "var(--primary)", fontWeight: 600 }}>
                    Optional manual per-file overrides (leave blank to extract strictly from sheet)
                  </summary>
                  <div className="table-wrap" style={{ marginTop: 8 }}>
                    <table>
                      <thead>
                        <tr>
                          <th>File</th>
                          <th>Student Name (optional)</th>
                          <th>Roll Number (optional)</th>
                          <th>Institution (optional)</th>
                          <th>Set</th>
                        </tr>
                      </thead>
                      <tbody>
                        {batchItems.map((row, idx) => (
                          <tr key={idx}>
                            <td className="mono">{row.file.name}</td>
                            <td>
                              <input
                                className="input"
                                placeholder="Auto from sheet"
                                value={row.full_name}
                                onChange={(e) => {
                                  const next = [...batchItems];
                                  next[idx].full_name = e.target.value;
                                  setBatchItems(next);
                                }}
                              />
                            </td>
                            <td>
                              <input
                                className="input mono"
                                placeholder="Auto from sheet"
                                value={row.roll_number}
                                onChange={(e) => {
                                  const next = [...batchItems];
                                  next[idx].roll_number = e.target.value;
                                  setBatchItems(next);
                                }}
                              />
                            </td>
                            <td>
                              <input
                                className="input"
                                placeholder="Auto from sheet"
                                value={row.institution}
                                onChange={(e) => {
                                  const next = [...batchItems];
                                  next[idx].institution = e.target.value;
                                  setBatchItems(next);
                                }}
                              />
                            </td>
                            <td>
                              <select
                                className="select"
                                value={row.exam_set_id}
                                onChange={(e) => {
                                  const next = [...batchItems];
                                  next[idx].exam_set_id = e.target.value;
                                  setBatchItems(next);
                                }}
                              >
                                {(currentExam?.sets || []).map((s) => (
                                  <option key={s.id} value={s.id}>
                                    Set {s.set_code}
                                  </option>
                                ))}
                              </select>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              </div>
            )}

            <label className="checkbox-row">
              <input type="checkbox" checked={multiMarksAsWrong} onChange={(e) => setMultiMarksAsWrong(e.target.checked)} />
              <span>If more than 1 answer is selected on a question, mark it WRONG automatically (do not pause for manual review)</span>
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={replaceExisting} onChange={(e) => setReplaceExisting(e.target.checked)} />
              <span>Re-evaluate &amp; replace if a Roll Number already exists in this exam</span>
            </label>

            <button type="submit" className="btn btn-indigo btn-full-sm" disabled={submitting || batchItems.length === 0}>
              <FileSpreadsheet size={15} aria-hidden="true" />{" "}
              {submitting
                ? "Processing PDF & Building Excel..."
                : `Execute Batch & Generate Excel (${batchItems.length} file${batchItems.length === 1 ? "" : "s"})`}
            </button>
          </form>

          {activeBatchStatus && (
            <div style={{ marginTop: 18 }}>
              <div
                className={`alert ${activeBatchStatus.failed_count > 0 ? "alert-warning" : "alert-success"}`}
                style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}
              >
                <span>
                  Batch Status: <strong>{activeBatchStatus.status}</strong> — Pages/Students: {activeBatchStatus.total_count},
                  Evaluated: {activeBatchStatus.completed_count}, Pending Review: {activeBatchStatus.pending_review_count},
                  Failed: {activeBatchStatus.failed_count}
                </span>
                {activeBatchStatus.excel_download_url && (
                  <a className="btn btn-teal btn-sm" href={activeBatchStatus.excel_download_url}>
                    <Download size={14} aria-hidden="true" /> Download Batch Excel (.xlsx)
                  </a>
                )}
              </div>

              {activeBatchStatus.excel_headers && activeBatchStatus.excel_rows && activeBatchStatus.excel_rows.length > 0 && (
                <div className="table-wrap" style={{ marginTop: 12 }}>
                  <table>
                    <thead>
                      <tr>
                        {activeBatchStatus.excel_headers.map((h) => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {activeBatchStatus.excel_rows.map((row, rIdx) => (
                        <tr key={rIdx}>
                          {row.map((cell, cIdx) => (
                            <td key={cIdx} className={cIdx <= 1 || cIdx >= row.length - 5 ? "mono" : undefined}>
                              {cell === "" || cell === null || cell === undefined ? "—" : String(cell)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {(activeBatchStatus.submissions.some((s) => s.error_message) ||
                (activeBatchStatus.batch_errors && activeBatchStatus.batch_errors.length > 0)) && (
                <div className="alert alert-error" style={{ marginTop: 10 }}>
                  <strong>Batch Processing Notes / Errors:</strong>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                    {activeBatchStatus.submissions
                      .filter((s) => s.error_message)
                      .map((s) => (
                        <li key={s.id}>
                          <span className="mono">{s.roll_number}</span>
                          {s.student_name ? ` (${s.student_name})` : ""}: {s.error_message}
                        </li>
                      ))}
                    {(activeBatchStatus.batch_errors || []).map((be, i) => (
                      <li key={`be-${i}`}>
                        <span className="mono">{be.roll_number || be.filename || `Page ${be.page_label || i + 1}`}</span>: {be.error_message}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {activeBatchStatus.submissions.some((s) => s.submission_status === "MANUAL_REVIEW") && (
                <div className="alert alert-warning" style={{ marginTop: 10 }}>
                  <strong>Sheets Paused for Manual Review:</strong>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
                    {activeBatchStatus.submissions
                      .filter((s) => s.submission_status === "MANUAL_REVIEW")
                      .map((s) => (
                        <Link key={s.id} to={`/workspace/${s.uploaded_document_id}`} className="btn btn-sm btn-info">
                          Open Workspace ({s.roll_number})
                        </Link>
                      ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {mode === "INDIVIDUAL" && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Submitted Answer Sheets ({filteredSubmissions.length})</h3>
            <button type="button" className="btn btn-sm btn-info" onClick={() => loadData()}>
              <RefreshCw size={14} aria-hidden="true" /> Refresh
            </button>
          </div>

          <div className="filter-toolbar">
            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="sub-search">Search Student / Roll</label>
              <div style={{ position: "relative" }}>
                <Search
                  size={15}
                  aria-hidden="true"
                  style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)" }}
                />
                <input
                  id="sub-search"
                  className="input"
                  style={{ paddingLeft: 32 }}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Name, roll number, exam..."
                />
              </div>
            </div>

            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="sub-filter-exam">Examination</label>
              <select id="sub-filter-exam" className="select" value={filterExamId} onChange={(e) => setFilterExamId(e.target.value)}>
                <option value="">All Examinations</option>
                {exams.map((ex) => (
                  <option key={ex.id} value={ex.id}>
                    {ex.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="sub-filter-status">Status</label>
              <select id="sub-filter-status" className="select" value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
                <option value="">All Statuses</option>
                <option value="FINALIZED">FINALIZED</option>
                <option value="READY_FOR_SCORING">READY_FOR_SCORING</option>
                <option value="MANUAL_REVIEW">MANUAL_REVIEW</option>
                <option value="IDENTITY_CONFIRMATION_REQUIRED">IDENTITY_CONFIRMATION_REQUIRED</option>
                <option value="FAILED">FAILED</option>
              </select>
            </div>

            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="sub-sort">Sort By</label>
              <select
                id="sub-sort"
                className="select"
                value={sortOption}
                onChange={(e) => setSortOption(e.target.value as typeof sortOption)}
              >
                <option value="NEWEST">Newest First</option>
                <option value="SCORE_DESC">Highest Score</option>
                <option value="ROLL_ASC">Roll Number (A–Z)</option>
                <option value="NAME_ASC">Student Name (A–Z)</option>
              </select>
            </div>

            {(searchQuery || filterExamId || filterStatus) && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setSearchQuery("");
                  setFilterExamId("");
                  setFilterStatus("");
                }}
              >
                Clear Filters
              </button>
            )}
          </div>

          {pagedSubmissions.length === 0 ? (
            <p style={{ color: "var(--text-muted)", fontSize: "0.86rem", margin: "8px 0 0" }}>
              No submissions match the selected filters.
            </p>
          ) : (
            <>
              <div className="table-wrap desktop-table-only">
                <table>
                  <thead>
                    <tr>
                      <th>Student</th>
                      <th>Roll Number</th>
                      <th>Exam &amp; Set</th>
                      <th>Identity</th>
                      <th>Status</th>
                      <th>Score</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pagedSubmissions.map((s) => (
                      <tr key={s.id}>
                        <td>
                          <strong>{s.student_name || "—"}</strong>
                        </td>
                        <td className="mono">{s.roll_number}</td>
                        <td>
                          {s.exam_name} (Set {s.set_code})
                        </td>
                        <td>
                          {s.identity_confirmed ? (
                            <StatusBadge status="CONFIRMED" label="Confirmed" />
                          ) : (
                            <button type="button" className="btn btn-sm btn-primary" onClick={() => openConfirmModal(s)}>
                              Confirm Details
                            </button>
                          )}
                        </td>
                        <td>
                          <StatusBadge status={s.submission_status} />
                          {s.error_message && <div style={{ fontSize: "0.75rem", color: "var(--red)", marginTop: 2 }}>{s.error_message}</div>}
                        </td>
                        <td className="mono">{s.total_marks || "—"}</td>
                        <td>
                          <Link to={`/workspace/${s.uploaded_document_id}`} className="btn btn-sm btn-info">
                            Open Workspace
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mobile-cards-only">
                {pagedSubmissions.map((s) => (
                  <div key={s.id} className="mobile-data-card">
                    <div className="mobile-card-top">
                      <div>
                        <strong>{s.student_name || "—"}</strong>
                        <div className="mono" style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                          {s.roll_number}
                        </div>
                      </div>
                      <StatusBadge status={s.submission_status} />
                    </div>

                    <div className="mobile-card-kv">
                      <div>
                        <div className="mobile-kv-label">Exam &amp; Set</div>
                        <div>
                          {s.exam_name} (Set {s.set_code})
                        </div>
                      </div>
                      <div>
                        <div className="mobile-kv-label">Score</div>
                        <div className="mono">
                          <strong>{s.total_marks ? `${s.total_marks}${s.maximum_marks ? ` / ${s.maximum_marks}` : ""}` : "—"}</strong>
                        </div>
                      </div>
                      <div>
                        <div className="mobile-kv-label">Identity</div>
                        <div>
                          {s.identity_confirmed ? (
                            <StatusBadge status="CONFIRMED" label="Confirmed" />
                          ) : (
                            <StatusBadge status="PENDING" label="Unconfirmed" />
                          )}
                        </div>
                      </div>
                    </div>

                    {s.error_message && <div style={{ fontSize: "0.78rem", color: "var(--red)" }}>{s.error_message}</div>}

                    <div className="mobile-card-actions">
                      {!s.identity_confirmed && (
                        <button type="button" className="btn btn-sm btn-primary" onClick={() => openConfirmModal(s)}>
                          Confirm Details
                        </button>
                      )}
                      <Link to={`/workspace/${s.uploaded_document_id}`} className="btn btn-sm btn-info" style={{ flex: 1 }}>
                        Open Workspace
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}

          {totalPages > 1 && (
            <div className="pagination-bar">
              <span>
                Page {safePage} of {totalPages} ({filteredSubmissions.length} records)
              </span>
              <div style={{ display: "flex", gap: 8 }}>
                <button type="button" className="btn btn-sm" disabled={safePage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={safePage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
