import React, { useEffect, useMemo, useState } from "react";
import { Check, CheckCheck, Edit3, FilePlus2, Lock, Trash2, Upload } from "lucide-react";
import { ApiRequestError, apiRequest, apiUploadWithProgress } from "../api/client";
import { FileDropZone } from "../components/FileDropZone";
import { ReauthModal } from "../components/ReauthModal";
import { StatusBadge } from "../components/StatusBadge";
import type { AnswerKeyVersion, Exam, UserInfo } from "../types/api";

export const ExamsPage: React.FC<{ user: UserInfo }> = ({ user }) => {
  const isPriv = user.roles.some((r) => r === "SUPER_ADMIN" || r === "REVIEWER");
  const [exams, setExams] = useState<Exam[]>([]);
  const [selectedExam, setSelectedExam] = useState<Exam | null>(null);
  const [answerKeys, setAnswerKeys] = useState<AnswerKeyVersion[]>([]);
  const [activeKey, setActiveKey] = useState<AnswerKeyVersion | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reauthOpen, setReauthOpen] = useState(false);
  const [pendingAction, setPendingAction] = useState<(() => Promise<void>) | null>(null);
  const [confirmDeleteExamId, setConfirmDeleteExamId] = useState<string | null>(null);
  const [deletingExamId, setDeletingExamId] = useState<string | null>(null);

  // Create exam form state
  const [name, setName] = useState("");
  const [examDate, setExamDate] = useState("2026-12-01");
  const [subject, setSubject] = useState("");
  const [org, setOrg] = useState("");
  const [totalQ, setTotalQ] = useState(10);
  const [correctMarks, setCorrectMarks] = useState("4.000");
  const [incorrectMarks, setIncorrectMarks] = useState("-1.000");
  const [unansweredMarks, setUnansweredMarks] = useState("0.000");

  // Edit exam modal state
  const [editingExam, setEditingExam] = useState<Exam | null>(null);
  const [editName, setEditName] = useState("");
  const [editDate, setEditDate] = useState("");
  const [editSubject, setEditSubject] = useState("");
  const [editOrg, setEditOrg] = useState("");
  const [editTotalQ, setEditTotalQ] = useState(10);
  const [editStatus, setEditStatus] = useState("ACTIVE");
  const [savingEdit, setSavingEdit] = useState(false);

  // Answer key upload
  const [selectedSetId, setSelectedSetId] = useState("");
  const [keyFiles, setKeyFiles] = useState<File[]>([]);
  const [autoSplitMergedKey, setAutoSplitMergedKey] = useState(true);
  const [uploadingKeys, setUploadingKeys] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [verifyingAll, setVerifyingAll] = useState(false);
  const [keyFilter, setKeyFilter] = useState<"ALL" | "UNVERIFIED" | "DROPPED">("ALL");

  const loadExams = async () => {
    const list = await apiRequest<Exam[]>("/exams");
    setExams(list);
    if (list.length > 0 && !selectedExam) {
      selectExam(list[0]);
    }
  };

  const selectExam = async (exam: Exam) => {
    setSelectedExam(exam);
    if (exam.sets.length > 0) setSelectedSetId(exam.sets[0].id);
    if (isPriv) {
      const keys = await apiRequest<AnswerKeyVersion[]>(`/admin/exams/${exam.id}/answer-keys`);
      setAnswerKeys(keys);
      setActiveKey(keys[0] || null);
    }
  };

  useEffect(() => {
    loadExams().catch(() => {});
  }, []);

  const handleCreateExam = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    try {
      const created = await apiRequest<Exam>("/admin/exams", {
        method: "POST",
        body: JSON.stringify({
          name,
          exam_date: examDate,
          subject,
          organization: org,
          total_questions: Number(totalQ),
          available_sets: ["A", "B", "C", "D"],
          marking_config: {
            correct_marks: correctMarks,
            incorrect_marks: incorrectMarks,
            unanswered_marks: unansweredMarks,
          },
        }),
      });
      setName("");
      setNotice(`Created examination "${created.name}" with Sets A-D.`);
      await loadExams();
      await selectExam(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create exam");
    }
  };

  const openEditModal = (ex: Exam) => {
    setEditingExam(ex);
    setEditName(ex.name);
    setEditDate(ex.exam_date);
    setEditSubject(ex.subject || "");
    setEditOrg(ex.organization || "");
    setEditTotalQ(ex.total_questions);
    setEditStatus(ex.status || "ACTIVE");
  };

  const handleSaveEditExam = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingExam || savingEdit) return;
    setError("");
    setNotice("");
    setSavingEdit(true);
    try {
      const updated = await apiRequest<Exam>(`/admin/exams/${editingExam.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: editName,
          exam_date: editDate,
          subject: editSubject,
          organization: editOrg,
          total_questions: Number(editTotalQ),
          status: editStatus,
        }),
      });
      setExams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      if (selectedExam?.id === updated.id) {
        setSelectedExam(updated);
      }
      setEditingExam(null);
      setNotice(`Updated examination "${updated.name}".`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update examination");
    } finally {
      setSavingEdit(false);
    }
  };

  const handleUploadAnswerKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedExam || keyFiles.length === 0 || uploadingKeys) return;
    setError("");
    setNotice("");
    setUploadingKeys(true);
    setUploadProgress(5);
    try {
      const fd = new FormData();
      if (selectedSetId) fd.append("exam_set_id", selectedSetId);
      fd.append("auto_detect_set", autoSplitMergedKey ? "true" : "false");
      fd.append("auto_split_merged", autoSplitMergedKey ? "true" : "false");
      fd.append("auto_parse", "true");
      keyFiles.forEach((f) => fd.append("files", f));
      const res = await apiUploadWithProgress<{
        versions: AnswerKeyVersion[];
        errors: Array<{ filename: string; set_code: string; error_message: string }>;
        created_count: number;
        parsed_count: number;
      }>(`/admin/exams/${selectedExam.id}/answer-keys/batch`, fd, (pct) => setUploadProgress(pct));
      await selectExam(selectedExam);
      if (res.versions.length > 0) {
        setActiveKey(res.versions[0]);
      }
      if (res.errors.length > 0) {
        setError(res.errors.map((er) => `${er.filename} (Set ${er.set_code}): ${er.error_message}`).join(" | "));
      }
      if (res.parsed_count > 0) {
        const setsList = res.versions
          .filter((v) => v.status === "PARSED")
          .map((v) => `Set ${v.set_code} v${v.version_number}`)
          .join(", ");
        setNotice(`Uploaded & parsed ${res.parsed_count} answer-key version(s): ${setsList}. Review and verify answers before publishing.`);
      } else if (res.versions.length > 0 && res.errors.length === 0) {
        setNotice(`Uploaded ${res.versions.length} answer-key version(s).`);
      }
      setKeyFiles([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Answer-key upload failed");
    } finally {
      setUploadingKeys(false);
      setUploadProgress(null);
    }
  };

  const handleEditKeyQuestion = async (qNum: number, rawAns: string, isDropped: boolean) => {
    if (!activeKey) return;
    setError("");
    try {
      const acceptedSets = rawAns
        .split("|")
        .map((grp) => grp.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean))
        .filter((g) => g.length > 0);
      await apiRequest(`/admin/answer-keys/${activeKey.id}/questions/${qNum}`, {
        method: "PATCH",
        body: JSON.stringify({
          accepted_answer_sets: acceptedSets,
          is_dropped: isDropped,
          is_verified: true,
        }),
      });
      const refreshed = await apiRequest<AnswerKeyVersion>(`/admin/answer-keys/${activeKey.id}/preview`);
      setActiveKey(refreshed);
      setAnswerKeys((prev) => prev.map((k) => (k.id === refreshed.id ? refreshed : k)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update answer key item");
    }
  };

  const handleVerifyAllQuestions = async () => {
    if (!activeKey || verifyingAll) return;
    setError("");
    setNotice("");
    setVerifyingAll(true);
    try {
      const updated = await apiRequest<AnswerKeyVersion>(`/admin/answer-keys/${activeKey.id}/verify-all`, {
        method: "POST",
        body: "{}",
      });
      setActiveKey(updated);
      setAnswerKeys((prev) => prev.map((k) => (k.id === updated.id ? updated : k)));
      setNotice(`Verified all ${updated.questions.length} questions for Set ${updated.set_code} v${updated.version_number}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to verify all questions");
    } finally {
      setVerifyingAll(false);
    }
  };

  const handlePublishKey = async () => {
    if (!activeKey || !selectedExam) return;
    const exec = async () => {
      await apiRequest(`/admin/answer-keys/${activeKey.id}/publish`, {
        method: "POST",
        body: JSON.stringify({ confirm_all_verified: true }),
      });
      const keys = await apiRequest<AnswerKeyVersion[]>(`/admin/exams/${selectedExam.id}/answer-keys`);
      setAnswerKeys(keys);
      setActiveKey(keys.find((k) => k.id === activeKey.id) || keys[0] || null);
      setNotice("Official answer key published and locked as immutable version.");
    };
    try {
      await exec();
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "REAUTHENTICATION_REQUIRED") {
        setPendingAction(() => exec);
        setReauthOpen(true);
      } else {
        setError(err instanceof Error ? err.message : "Publish failed");
      }
    }
  };

  const handleDeleteExam = async (exam: Exam) => {
    setError("");
    setNotice("");
    const exec = async () => {
      setDeletingExamId(exam.id);
      try {
        await apiRequest(`/admin/exams/${exam.id}`, { method: "DELETE" });
        const remaining = await apiRequest<Exam[]>("/exams");
        setExams(remaining);
        setConfirmDeleteExamId(null);
        if (selectedExam?.id === exam.id) {
          if (remaining.length > 0) {
            await selectExam(remaining[0]);
          } else {
            setSelectedExam(null);
            setAnswerKeys([]);
            setActiveKey(null);
          }
        }
        setNotice(`Deleted examination "${exam.name}".`);
      } finally {
        setDeletingExamId(null);
      }
    };
    try {
      await exec();
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "REAUTHENTICATION_REQUIRED") {
        setPendingAction(() => exec);
        setReauthOpen(true);
      } else {
        setError(err instanceof Error ? err.message : "Failed to delete examination");
      }
    }
  };

  const filteredKeyQuestions = useMemo(() => {
    if (!activeKey) return [];
    if (keyFilter === "UNVERIFIED") return activeKey.questions.filter((q) => !q.is_verified);
    if (keyFilter === "DROPPED") return activeKey.questions.filter((q) => q.is_dropped);
    return activeKey.questions;
  }, [activeKey, keyFilter]);

  const editableKey = Boolean(activeKey && activeKey.status !== "PUBLISHED" && activeKey.status !== "SUPERSEDED");

  return (
    <div>
      <ReauthModal
        open={reauthOpen}
        onClose={() => setReauthOpen(false)}
        onConfirmed={async () => {
          setReauthOpen(false);
          if (pendingAction) await pendingAction();
        }}
      />

      {editingExam && (
        <div
          className="modal-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setEditingExam(null);
          }}
        >
          <div className="modal-box" role="dialog" aria-modal="true" aria-labelledby="edit-exam-title">
            <div className="card-header">
              <h3 id="edit-exam-title" className="card-title">
                <Edit3 size={17} aria-hidden="true" /> Edit Examination
              </h3>
            </div>
            <form onSubmit={handleSaveEditExam}>
              <div className="field">
                <label htmlFor="edit-ex-name">Examination Name</label>
                <input id="edit-ex-name" className="input" value={editName} onChange={(e) => setEditName(e.target.value)} required />
              </div>
              <div className="grid-2">
                <div className="field">
                  <label htmlFor="edit-ex-date">Exam Date</label>
                  <input id="edit-ex-date" className="input" type="date" value={editDate} onChange={(e) => setEditDate(e.target.value)} required />
                </div>
                <div className="field">
                  <label htmlFor="edit-ex-status">Status</label>
                  <select id="edit-ex-status" className="select" value={editStatus} onChange={(e) => setEditStatus(e.target.value)}>
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="DRAFT">DRAFT</option>
                    <option value="ARCHIVED">ARCHIVED</option>
                  </select>
                </div>
              </div>
              <div className="grid-3">
                <div className="field">
                  <label htmlFor="edit-ex-sub">Subject</label>
                  <input id="edit-ex-sub" className="input" value={editSubject} onChange={(e) => setEditSubject(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="edit-ex-org">Department / Org</label>
                  <input id="edit-ex-org" className="input" value={editOrg} onChange={(e) => setEditOrg(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="edit-ex-q">Total Questions</label>
                  <input
                    id="edit-ex-q"
                    className="input"
                    type="number"
                    min={1}
                    max={500}
                    value={editTotalQ}
                    onChange={(e) => setEditTotalQ(Number(e.target.value))}
                  />
                </div>
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, flexWrap: "wrap" }}>
                <button type="button" className="btn" onClick={() => setEditingExam(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={savingEdit}>
                  {savingEdit ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <div className="page-header">
        <div>
          <h2>Examinations &amp; Official Answer Keys</h2>
          <span className="page-subtitle">
            Configure examinations, paper sets, marking schemes, and verify official answer keys.
          </span>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-success">{notice}</div>}

      <div className="grid-2">
        {isPriv && (
          <div className="card">
            <div className="card-header">
              <h3 className="card-title">
                <FilePlus2 size={17} aria-hidden="true" /> Create Examination
              </h3>
            </div>
            <form onSubmit={handleCreateExam}>
              <div className="grid-2">
                <div className="field">
                  <label htmlFor="new-ex-name">Examination Name</label>
                  <input id="new-ex-name" className="input" value={name} onChange={(e) => setName(e.target.value)} required />
                </div>
                <div className="field">
                  <label htmlFor="new-ex-date">Date</label>
                  <input id="new-ex-date" className="input" type="date" value={examDate} onChange={(e) => setExamDate(e.target.value)} required />
                </div>
              </div>
              <div className="grid-3">
                <div className="field">
                  <label htmlFor="new-ex-sub">Subject</label>
                  <input id="new-ex-sub" className="input" value={subject} onChange={(e) => setSubject(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="new-ex-org">Department / Org</label>
                  <input id="new-ex-org" className="input" value={org} onChange={(e) => setOrg(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="new-ex-q">Total Questions</label>
                  <input id="new-ex-q" className="input" type="number" min={1} max={500} value={totalQ} onChange={(e) => setTotalQ(Number(e.target.value))} />
                </div>
              </div>
              <div className="grid-3">
                <div className="field">
                  <label htmlFor="new-ex-corr">Correct Marks</label>
                  <input id="new-ex-corr" className="input mono" value={correctMarks} onChange={(e) => setCorrectMarks(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="new-ex-inc">Incorrect Penalty</label>
                  <input id="new-ex-inc" className="input mono" value={incorrectMarks} onChange={(e) => setIncorrectMarks(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="new-ex-un">Unattempted Marks</label>
                  <input id="new-ex-un" className="input mono" value={unansweredMarks} onChange={(e) => setUnansweredMarks(e.target.value)} />
                </div>
              </div>
              <button type="submit" className="btn btn-primary btn-full-sm">
                Create Exam &amp; Paper Sets
              </button>
            </form>
          </div>
        )}

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Configured Examinations</h3>
            <span className="badge badge-slate">{exams.length} exams</span>
          </div>

          <div className="table-wrap desktop-table-only">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Date</th>
                  <th>Questions</th>
                  <th>Sets</th>
                  <th>Marking</th>
                  <th>Status</th>
                  {isPriv && <th>Actions</th>}
                </tr>
              </thead>
              <tbody>
                {exams.length === 0 && (
                  <tr>
                    <td colSpan={isPriv ? 7 : 6} style={{ color: "var(--text-muted)", textAlign: "center" }}>
                      No examinations configured.
                    </td>
                  </tr>
                )}
                {exams.map((ex) => (
                  <tr
                    key={ex.id}
                    onClick={() => selectExam(ex)}
                    style={{
                      cursor: "pointer",
                      background: selectedExam?.id === ex.id ? "var(--indigo-bg)" : undefined,
                    }}
                  >
                    <td>
                      <strong>{ex.name}</strong>
                    </td>
                    <td>{ex.exam_date}</td>
                    <td className="mono">{ex.total_questions}</td>
                    <td>{ex.sets.map((s) => s.set_code).join(", ")}</td>
                    <td className="mono">
                      {ex.active_marking_scheme
                        ? `+${ex.active_marking_scheme.correct_marks} / ${ex.active_marking_scheme.incorrect_marks}`
                        : "None"}
                    </td>
                    <td>
                      <StatusBadge status={ex.status || "ACTIVE"} />
                    </td>
                    {isPriv && (
                      <td onClick={(e) => e.stopPropagation()} style={{ whiteSpace: "nowrap" }}>
                        {confirmDeleteExamId === ex.id ? (
                          <div style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              disabled={deletingExamId === ex.id}
                              onClick={() => handleDeleteExam(ex)}
                            >
                              {deletingExamId === ex.id ? "Deleting..." : "Confirm Delete"}
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              disabled={deletingExamId === ex.id}
                              onClick={() => setConfirmDeleteExamId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div style={{ display: "inline-flex", gap: 6 }}>
                            <button type="button" className="btn btn-sm btn-info" onClick={() => openEditModal(ex)} title={`Edit ${ex.name}`}>
                              <Edit3 size={13} aria-hidden="true" /> Edit
                            </button>
                            <button type="button" className="btn btn-sm btn-danger" title={`Delete ${ex.name}`} onClick={() => setConfirmDeleteExamId(ex.id)}>
                              <Trash2 size={13} aria-hidden="true" /> Delete
                            </button>
                          </div>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mobile-cards-only">
            {exams.length === 0 && (
              <p style={{ color: "var(--text-muted)", fontSize: "0.86rem", margin: 0 }}>No examinations configured.</p>
            )}
            {exams.map((ex) => (
              <div
                key={ex.id}
                className={`mobile-data-card ${selectedExam?.id === ex.id ? "selected" : ""}`}
                onClick={() => selectExam(ex)}
              >
                <div className="mobile-card-top">
                  <div>
                    <strong>{ex.name}</strong>
                    <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>{ex.exam_date}</div>
                  </div>
                  <StatusBadge status={ex.status || "ACTIVE"} />
                </div>
                <div className="mobile-card-kv">
                  <div>
                    <div className="mobile-kv-label">Questions</div>
                    <div className="mono">{ex.total_questions}</div>
                  </div>
                  <div>
                    <div className="mobile-kv-label">Sets</div>
                    <div>{ex.sets.map((s) => s.set_code).join(", ")}</div>
                  </div>
                  <div>
                    <div className="mobile-kv-label">Marking</div>
                    <div className="mono">
                      {ex.active_marking_scheme
                        ? `+${ex.active_marking_scheme.correct_marks} / ${ex.active_marking_scheme.incorrect_marks}`
                        : "None"}
                    </div>
                  </div>
                </div>
                {isPriv && (
                  <div className="mobile-card-actions" onClick={(e) => e.stopPropagation()}>
                    {confirmDeleteExamId === ex.id ? (
                      <>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={deletingExamId === ex.id}
                          onClick={() => handleDeleteExam(ex)}
                        >
                          {deletingExamId === ex.id ? "Deleting..." : "Confirm Delete"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={deletingExamId === ex.id}
                          onClick={() => setConfirmDeleteExamId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <>
                        <button type="button" className="btn btn-sm btn-info" onClick={() => openEditModal(ex)}>
                          <Edit3 size={13} aria-hidden="true" /> Edit
                        </button>
                        <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirmDeleteExamId(ex.id)}>
                          <Trash2 size={13} aria-hidden="true" /> Delete
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      {isPriv && selectedExam && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Official Answer-Key Management — {selectedExam.name}</h3>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {answerKeys.map((kv) => (
                <button
                  key={kv.id}
                  type="button"
                  className={`btn btn-sm ${activeKey?.id === kv.id ? "btn-primary" : "btn-info"}`}
                  onClick={() => setActiveKey(kv)}
                >
                  Set {kv.set_code} v{kv.version_number} ({kv.status})
                </button>
              ))}
            </div>
          </div>

          <form onSubmit={handleUploadAnswerKey} style={{ marginBottom: 16 }}>
            <div className="grid-2" style={{ alignItems: "start" }}>
              <div className="field">
                <label htmlFor="ak-paper-set">Default Paper Set</label>
                <select id="ak-paper-set" className="select" value={selectedSetId} onChange={(e) => setSelectedSetId(e.target.value)}>
                  {selectedExam.sets.map((s) => (
                    <option key={s.id} value={s.id}>
                      Set {s.set_code}
                    </option>
                  ))}
                </select>
                <label className="checkbox-row" style={{ marginTop: 10 }}>
                  <input
                    type="checkbox"
                    checked={autoSplitMergedKey}
                    onChange={(e) => setAutoSplitMergedKey(e.target.checked)}
                  />
                  <span>Auto-detect Paper Set &amp; split merged multi-set Answer-Key PDFs</span>
                </label>
                <button type="submit" className="btn btn-indigo btn-full-sm" disabled={uploadingKeys || keyFiles.length === 0}>
                  <Upload size={15} aria-hidden="true" />{" "}
                  {uploadingKeys ? "Uploading & Parsing..." : "Upload & Parse Key PDFs"}
                </button>
              </div>

              <FileDropZone
                label="Official Answer-Key PDF / Merged PDFs / Images"
                hint="Select 1 or multiple PDF, JPG, PNG files (max 25 MB each)"
                multiple
                files={keyFiles}
                onFilesChange={setKeyFiles}
                disabled={uploadingKeys}
                progress={uploadProgress}
                progressLabel={uploadProgress !== null && uploadProgress >= 100 ? "Parsing official answer key..." : undefined}
              />
            </div>
          </form>

          {activeKey && (
            <div>
              <div className="card-header" style={{ marginBottom: 10 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <strong>
                    Set {activeKey.set_code} — Version {activeKey.version_number}
                  </strong>
                  <StatusBadge status={activeKey.status} />
                  {activeKey.status === "PUBLISHED" && (
                    <span style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                      <Lock size={13} style={{ verticalAlign: "middle" }} aria-hidden="true" /> Immutable (approved by{" "}
                      {activeKey.approved_by})
                    </span>
                  )}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className={`btn btn-sm ${keyFilter === "ALL" ? "btn-primary" : ""}`}
                    onClick={() => setKeyFilter("ALL")}
                  >
                    All ({activeKey.questions.length})
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${keyFilter === "UNVERIFIED" ? "btn-primary" : "btn-warning"}`}
                    onClick={() => setKeyFilter("UNVERIFIED")}
                  >
                    Unverified ({activeKey.questions.filter((q) => !q.is_verified).length})
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${keyFilter === "DROPPED" ? "btn-primary" : ""}`}
                    onClick={() => setKeyFilter("DROPPED")}
                  >
                    Dropped ({activeKey.questions.filter((q) => q.is_dropped).length})
                  </button>
                </div>

                {editableKey && (
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span className="badge badge-blue">
                      {activeKey.questions.filter((q) => q.is_verified).length} / {activeKey.questions.length} verified
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm btn-teal"
                      disabled={verifyingAll || activeKey.questions.length === 0 || activeKey.questions.every((q) => q.is_verified)}
                      onClick={handleVerifyAllQuestions}
                    >
                      <CheckCheck size={14} aria-hidden="true" />{" "}
                      {verifyingAll ? "Verifying..." : activeKey.questions.every((q) => q.is_verified) ? "All Verified" : "Verify All"}
                    </button>
                    <button type="button" className="btn btn-success" onClick={handlePublishKey}>
                      <Check size={15} aria-hidden="true" /> Approve &amp; Publish Key
                    </button>
                  </div>
                )}
              </div>

              <div className="table-wrap desktop-table-only">
                <table>
                  <thead>
                    <tr>
                      <th>Q#</th>
                      <th>Accepted Options</th>
                      <th>Dropped</th>
                      <th>Verified</th>
                      {editableKey && (
                        <th>
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                            <span>Quick Edit</span>
                            {activeKey.questions.length > 0 && (
                              <button
                                type="button"
                                className="btn btn-sm btn-teal"
                                disabled={verifyingAll || activeKey.questions.every((q) => q.is_verified)}
                                onClick={handleVerifyAllQuestions}
                              >
                                <CheckCheck size={13} aria-hidden="true" />{" "}
                                {verifyingAll
                                  ? "Verifying..."
                                  : activeKey.questions.every((q) => q.is_verified)
                                    ? "All Verified"
                                    : "Verify All"}
                              </button>
                            )}
                          </div>
                        </th>
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {filteredKeyQuestions.map((q) => (
                      <KeyQuestionRow
                        key={q.question_number}
                        q={q}
                        editable={editableKey}
                        onSave={handleEditKeyQuestion}
                      />
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mobile-cards-only">
                {filteredKeyQuestions.map((q) => (
                  <KeyQuestionMobileCard
                    key={q.question_number}
                    q={q}
                    editable={editableKey}
                    onSave={handleEditKeyQuestion}
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const KeyQuestionRow: React.FC<{
  q: AnswerKeyVersion["questions"][number];
  editable: boolean;
  onSave: (qNum: number, rawAns: string, isDropped: boolean) => Promise<void>;
}> = ({ q, editable, onSave }) => {
  const initial = q.accepted_answer_sets.map((s) => s.join(",")).join(" | ");
  const [val, setVal] = useState(initial);
  const [dropped, setDropped] = useState(q.is_dropped);

  useEffect(() => {
    setVal(q.accepted_answer_sets.map((s) => s.join(",")).join(" | "));
    setDropped(q.is_dropped);
  }, [q]);

  return (
    <tr>
      <td className="mono">{q.question_number}</td>
      <td className="mono">{initial || "—"}</td>
      <td>{q.is_dropped ? "Yes" : "No"}</td>
      <td>
        <StatusBadge status={q.is_verified ? "VERIFIED" : "UNVERIFIED"} label={q.is_verified ? "Verified" : "Unverified"} />
      </td>
      {editable && (
        <td>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <input
              className="input mono"
              style={{ width: 110, padding: "4px 6px", minHeight: 32 }}
              value={val}
              onChange={(e) => setVal(e.target.value)}
              placeholder="A or A|C"
              aria-label={`Accepted option for Question ${q.question_number}`}
            />
            <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: "0.78rem" }}>
              <input type="checkbox" checked={dropped} onChange={(e) => setDropped(e.target.checked)} /> Drop
            </label>
            <button type="button" className="btn btn-sm btn-verify" onClick={() => onSave(q.question_number, val, dropped)}>
              Verify
            </button>
          </div>
        </td>
      )}
    </tr>
  );
};

const KeyQuestionMobileCard: React.FC<{
  q: AnswerKeyVersion["questions"][number];
  editable: boolean;
  onSave: (qNum: number, rawAns: string, isDropped: boolean) => Promise<void>;
}> = ({ q, editable, onSave }) => {
  const initial = q.accepted_answer_sets.map((s) => s.join(",")).join(" | ");
  const [val, setVal] = useState(initial);
  const [dropped, setDropped] = useState(q.is_dropped);

  useEffect(() => {
    setVal(q.accepted_answer_sets.map((s) => s.join(",")).join(" | "));
    setDropped(q.is_dropped);
  }, [q]);

  return (
    <div className="mobile-data-card">
      <div className="mobile-card-top">
        <strong className="mono">
          Q{q.question_number}: {initial || "—"}
        </strong>
        <StatusBadge status={q.is_verified ? "VERIFIED" : "UNVERIFIED"} label={q.is_verified ? "Verified" : "Unverified"} />
      </div>
      {editable && (
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <input
            className="input mono"
            style={{ flex: 1, minWidth: 90 }}
            value={val}
            onChange={(e) => setVal(e.target.value)}
            placeholder="A or A|C"
            aria-label={`Accepted option for Question ${q.question_number}`}
          />
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.84rem" }}>
            <input type="checkbox" checked={dropped} onChange={(e) => setDropped(e.target.checked)} /> Drop
          </label>
          <button type="button" className="btn btn-sm btn-verify" onClick={() => onSave(q.question_number, val, dropped)}>
            Verify
          </button>
        </div>
      )}
    </div>
  );
};
