import hashlib
import io
from django.db import transaction
from django.db.models import Max
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from apps.common.storage import storage_service
from apps.documents.models import ProcessingJob, RecognizedAnswer, ReviewRecord
from apps.evaluations.models import GradingRun, GradingStatus
from apps.exams.models import Exam
from apps.students.models import StudentResultExport


REGISTER_HEADERS = [
    "Serial Number",
    "Student ID",
    "Student Name",
    "Roll Number",
    "Institution",
    "Examination",
    "Exam Date",
    "Paper Set",
    "Total Questions",
    "Correct Answers",
    "Incorrect Answers",
    "Unattempted",
    "Total Marks",
    "Maximum Marks",
    "Accuracy",
    "Evaluation Status",
    "Evaluated At",
]


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=10)
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _auto_fit_columns(ws) -> None:
    for column_cells in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in column_cells), default=10)
        ws.column_dimensions[column_cells[0].column_letter].width = min(max_len + 4, 40)


def build_register_rows(finalized_runs: list[GradingRun]) -> list[list]:
    rows = []
    for run in finalized_runs:
        sub = run.student_submission
        student = sub.student if sub else None
        exam_set = run.document.exam_set
        total_q = run.correct_count + run.incorrect_count + run.unanswered_count
        rows.append(
            [
                run.serial_number or "",
                str(student.id) if student else "",
                student.full_name if student else run.document.owner_user.username,
                student.roll_number if student else "N/A",
                student.institution if student else "",
                run.exam.name,
                run.exam.exam_date.isoformat(),
                exam_set.set_code if exam_set else "",
                total_q,
                run.correct_count,
                run.incorrect_count,
                run.unanswered_count,
                float(run.total_marks),
                float(run.maximum_marks),
                f"{run.accuracy_percentage}%",
                "Finalized",
                (run.finalized_at or run.evaluated_at).isoformat(),
            ]
        )
    return rows


def build_exam_register_xlsx(exam: Exam, finalized_runs: list[GradingRun]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Result Register"
    ws.append(REGISTER_HEADERS)
    _style_header_row(ws, 1, len(REGISTER_HEADERS))

    for row in build_register_rows(finalized_runs):
        ws.append(row)

    _auto_fit_columns(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_exam_summary_pdf(exam: Exam, finalized_runs: list[GradingRun]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f"Examination Result Register — {exam.name}", styles["Title"]),
        Paragraph(
            f"Date: {exam.exam_date.isoformat()} | Subject: {exam.subject or 'N/A'} | "
            f"Finalized Records: {len(finalized_runs)}",
            styles["Normal"],
        ),
        Spacer(1, 14),
    ]

    table_data = [
        ["S.No", "Student Name", "Roll No", "Set", "Correct", "Wrong", "Blank", "Marks", "Max", "Accuracy", "Status"]
    ]
    for run in finalized_runs:
        sub = run.student_submission
        student = sub.student if sub else None
        table_data.append(
            [
                str(run.serial_number or ""),
                (student.full_name if student else run.document.owner_user.username)[:28],
                (student.roll_number if student else "N/A")[:16],
                run.document.exam_set.set_code if run.document.exam_set else "",
                str(run.correct_count),
                str(run.incorrect_count),
                str(run.unanswered_count),
                str(run.total_marks),
                str(run.maximum_marks),
                f"{run.accuracy_percentage}%",
                "Finalized",
            ]
        )

    table = Table(table_data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)
    return buf.getvalue()


def generate_exam_register_export(*, exam: Exam, generated_by) -> StudentResultExport:
    """
    PostgreSQL-first export generator:
    Reads finalized GradingRuns from PostgreSQL, generates versioned Excel + PDF exports,
    stores them encrypted in private storage, and records StudentResultExport atomically.
    """
    finalized_runs = list(
        GradingRun.objects.select_related(
            "exam",
            "document",
            "document__exam_set",
            "document__owner_user",
            "student_submission",
            "student_submission__student",
        )
        .filter(exam=exam, status=GradingStatus.FINALIZED)
        .order_by("serial_number", "finalized_at")
    )

    xlsx_bytes = build_exam_register_xlsx(exam, finalized_runs)
    pdf_bytes = build_exam_summary_pdf(exam, finalized_runs)
    checksum = hashlib.sha256(xlsx_bytes).hexdigest()

    xlsx_key = storage_service.generate_key(f"exports/{exam.id}", "xlsx")
    pdf_key = storage_service.generate_key(f"exports/{exam.id}", "pdf")
    storage_service.write_bytes(xlsx_key, xlsx_bytes)
    storage_service.write_bytes(pdf_key, pdf_bytes)

    with transaction.atomic():
        Exam.objects.select_for_update().get(id=exam.id)
        max_ver = (
            StudentResultExport.objects.filter(exam=exam)
            .aggregate(m=Max("export_version"))
            .get("m")
            or 0
        )
        export = StudentResultExport.objects.create(
            exam=exam,
            export_version=max_ver + 1,
            storage_key=xlsx_key,
            pdf_storage_key=pdf_key,
            record_count=len(finalized_runs),
            checksum_sha256=checksum,
            generated_by=generated_by,
        )
    return export


def build_evaluation_pdf(grading_run: GradingRun, *, include_admin_details: bool = False) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=30, bottomMargin=30)
    styles = getSampleStyleSheet()
    sub = grading_run.student_submission
    student = sub.student if sub else None
    exam_set = grading_run.document.exam_set

    elements = [
        Paragraph(f"MCQ Evaluation Report — {grading_run.exam.name}", styles["Title"]),
        Spacer(1, 8),
        Paragraph(
            f"<b>Paper Set:</b> {exam_set.set_code if exam_set else 'N/A'} | "
            f"<b>Exam Date:</b> {grading_run.exam.exam_date.isoformat()} | "
            f"<b>Status:</b> {grading_run.status}",
            styles["Normal"],
        ),
    ]
    if student:
        elements.append(
            Paragraph(
                f"<b>Student:</b> {student.full_name} | <b>Roll No:</b> {student.roll_number} | "
                f"<b>Institution:</b> {student.institution or 'N/A'}",
                styles["Normal"],
            )
        )
    elements.extend(
        [
            Paragraph(
                f"<b>Score:</b> {grading_run.total_marks} / {grading_run.maximum_marks} | "
                f"<b>Accuracy:</b> {grading_run.accuracy_percentage}% | "
                f"<b>Correct:</b> {grading_run.correct_count} | "
                f"<b>Incorrect:</b> {grading_run.incorrect_count} | "
                f"<b>Unanswered:</b> {grading_run.unanswered_count}",
                styles["Normal"],
            ),
            Paragraph(
                f"<b>Negative Marking:</b> {grading_run.marking_scheme.incorrect_marks} | "
                f"<b>Evaluated At:</b> {(grading_run.finalized_at or grading_run.evaluated_at).isoformat()}",
                styles["Normal"],
            ),
            Spacer(1, 12),
        ]
    )

    if include_admin_details:
        review_count = ReviewRecord.objects.filter(recognized_answer__document=grading_run.document).count()
        err_jobs = ProcessingJob.objects.filter(document=grading_run.document, status="FAILED").count()
        revisions = grading_run.revisions.count()
        elements.extend(
            [
                Paragraph("<b>Administrator Audit & Processing Details</b>", styles["Heading3"]),
                Paragraph(
                    f"Document ID: {grading_run.document_id} | Answer Key v{grading_run.answer_key_version.version_number} | "
                    f"Marking Scheme v{grading_run.marking_scheme.version} | Engine v{grading_run.engine_version}",
                    styles["Normal"],
                ),
                Paragraph(
                    f"Human Corrections: {review_count} | Evaluation Revisions: {revisions} | Processing Errors: {err_jobs}",
                    styles["Normal"],
                ),
                Spacer(1, 10),
            ]
        )

    rows = [["Q#", "Submitted", "Official Key", "Status", "Awarded", "Max"]]
    for item in grading_run.items.order_by("question_number"):
        rows.append(
            [
                str(item.question_number),
                ", ".join(item.submitted_options) or "-",
                " / ".join("+".join(s) for s in item.accepted_answer_sets),
                item.result_status,
                str(item.awarded_marks),
                str(item.maximum_marks),
            ]
        )
    table = Table(rows, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)
    return buf.getvalue()


def build_evaluation_xlsx(grading_run: GradingRun, *, include_admin_details: bool = False) -> bytes:
    wb = Workbook()
    ws_sum = wb.active
    assert ws_sum is not None
    ws_sum.title = "Summary"
    sub = grading_run.student_submission
    student = sub.student if sub else None

    summary_rows = [
        ["Examination", grading_run.exam.name],
        ["Exam Date", grading_run.exam.exam_date.isoformat()],
        ["Paper Set", grading_run.document.exam_set.set_code if grading_run.document.exam_set else ""],
        ["Student Name", student.full_name if student else grading_run.document.owner_user.username],
        ["Roll Number", student.roll_number if student else "N/A"],
        ["Total Score", float(grading_run.total_marks)],
        ["Maximum Marks", float(grading_run.maximum_marks)],
        ["Correct Responses", grading_run.correct_count],
        ["Incorrect Responses", grading_run.incorrect_count],
        ["Unanswered Responses", grading_run.unanswered_count],
        ["Accuracy (%)", float(grading_run.accuracy_percentage)],
        ["Negative Marking", float(grading_run.marking_scheme.incorrect_marks)],
        ["Status", grading_run.status],
        ["Evaluated At", (grading_run.finalized_at or grading_run.evaluated_at).isoformat()],
    ]
    if include_admin_details:
        summary_rows.extend(
            [
                ["Document ID", str(grading_run.document_id)],
                ["Answer Key Version", grading_run.answer_key_version.version_number],
                ["Marking Scheme Version", grading_run.marking_scheme.version],
                ["Scoring Engine Version", grading_run.engine_version],
            ]
        )
    for r in summary_rows:
        ws_sum.append(r)
    _auto_fit_columns(ws_sum)

    ws_q = wb.create_sheet("Question Results")
    q_headers = ["Question #", "Submitted Options", "Accepted Key", "Result Status", "Awarded Marks", "Max Marks", "Review Status"]
    ws_q.append(q_headers)
    _style_header_row(ws_q, 1, len(q_headers))
    for item in grading_run.items.order_by("question_number"):
        ws_q.append(
            [
                item.question_number,
                ", ".join(item.submitted_options) or "-",
                " / ".join("+".join(s) for s in item.accepted_answer_sets),
                item.result_status,
                float(item.awarded_marks),
                float(item.maximum_marks),
                item.review_status,
            ]
        )
    _auto_fit_columns(ws_q)

    if include_admin_details:
        ws_adm = wb.create_sheet("Admin Audit & History")
        ws_adm.append(["Type", "Detail", "Actor", "Timestamp"])
        _style_header_row(ws_adm, 1, 4)
        for rr in ReviewRecord.objects.filter(recognized_answer__document=grading_run.document).select_related("reviewed_by", "recognized_answer"):
            ws_adm.append(
                [
                    f"Manual Correction Q{rr.recognized_answer.question_number}",
                    f"{rr.previous_answer} -> {rr.corrected_answer} ({rr.correction_reason})",
                    rr.reviewed_by.username if rr.reviewed_by else "N/A",
                    rr.reviewed_at.isoformat(),
                ]
            )
        for rev in grading_run.revisions.select_related("corrected_by"):
            ws_adm.append(
                [
                    f"Evaluation Revision #{rev.revision_number}",
                    f"{rev.previous_total_marks} -> {rev.new_total_marks} ({rev.correction_reason})",
                    rev.corrected_by.username if rev.corrected_by else "N/A",
                    rev.corrected_at.isoformat(),
                ]
            )
        for ra in RecognizedAnswer.objects.filter(document=grading_run.document):
            if ra.anomaly_flags:
                ws_adm.append(
                    [
                        f"OCR Flag Q{ra.question_number}",
                        f"Method={ra.recognition_method}, Conf={ra.calibrated_confidence}, Flags={ra.anomaly_flags}",
                        "OCR Worker",
                        ra.created_at.isoformat(),
                    ]
                )
        _auto_fit_columns(ws_adm)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_batch_excel_payload(batch) -> tuple[list[str], list[list], bytes]:
    """
    Build a batch-specific Excel sheet containing ONLY the students/pages from
    the uploaded batch PDF(s), preserving exact sheet metadata without fabricating
    missing fields (e.g. filenames as student names).
    """
    subs = list(
        batch.submissions.select_related(
            "student", "exam", "exam_set", "uploaded_document", "grading_run"
        ).order_by("submitted_at", "id")
    )

    records: list[dict] = []
    extra_keys_order: list[str] = []
    has_inst = False
    has_class = False
    has_subject = False
    has_exam_title = False
    has_email = False
    has_remarks = False

    def _register_extra(extra_dict: dict) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for k, v in (extra_dict or {}).items():
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                cleaned[ks] = vs
                if ks not in extra_keys_order:
                    extra_keys_order.append(ks)
        return cleaned

    for sub in subs:
        meta = dict(sub.ocr_extracted_metadata or {})
        student = sub.student
        run = getattr(sub, "grading_run", None)
        page_nums = meta.get("page_numbers") or []
        page_label = meta.get("page_label") or (", ".join(str(p) for p in page_nums) if page_nums else "1")
        batch_seq = int(meta.get("batch_seq") or (len(records) + 1))

        printed_name = (
            (student.full_name or "").strip()
            if meta.get("has_printed_name", True)
            else (meta.get("full_name") or "").strip()
        )
        printed_roll = (
            (student.roll_number or "").strip()
            if meta.get("has_printed_roll", True)
            else (meta.get("roll_number") or "").strip()
        )
        inst = (student.institution or meta.get("institution") or "").strip()
        cls_sem = (student.class_or_semester or meta.get("class_or_semester") or "").strip()
        subj = (meta.get("subject") or "").strip()
        exam_hdr = (meta.get("examination") or "").strip()
        eml = (student.email or meta.get("email") or "").strip()
        extras = _register_extra(meta.get("extra_details") or {})

        if inst:
            has_inst = True
        if cls_sem:
            has_class = True
        if subj:
            has_subject = True
        if exam_hdr:
            has_exam_title = True
        if eml:
            has_email = True

        set_code = (sub.exam_set.set_code if sub.exam_set else meta.get("set_code") or "").strip()
        remark = (sub.error_message or "").strip()
        if remark:
            has_remarks = True

        if run is not None:
            total_q: int | str = run.correct_count + run.incorrect_count + run.unanswered_count
            corr: int | str = run.correct_count
            wrong: int | str = run.incorrect_count
            blank: int | str = run.unanswered_count
            score: float | str = float(run.total_marks)
            max_m: float | str = float(run.maximum_marks)
            acc: str = f"{run.accuracy_percentage}%"
            st_label = run.status
        else:
            total_q = sub.exam_set.total_questions if sub.exam_set else batch.exam.total_questions
            corr = ""
            wrong = ""
            blank = ""
            score = ""
            max_m = ""
            acc = ""
            st_label = sub.submission_status

        records.append(
            {
                "batch_seq": batch_seq,
                "page_label": str(page_label),
                "full_name": printed_name,
                "roll_number": printed_roll,
                "institution": inst,
                "class_or_semester": cls_sem,
                "subject": subj,
                "examination": exam_hdr,
                "email": eml,
                "extras": extras,
                "set_code": set_code,
                "total_q": total_q,
                "correct": corr,
                "wrong": wrong,
                "blank": blank,
                "score": score,
                "max_marks": max_m,
                "accuracy": acc,
                "status": st_label,
                "remark": remark,
            }
        )

    for idx_err, err in enumerate(batch.batch_errors or [], start=1):
        meta = dict(err.get("meta") or {})
        inst = (meta.get("institution") or "").strip()
        cls_sem = (meta.get("class_or_semester") or "").strip()
        subj = (meta.get("subject") or "").strip()
        exam_hdr = (meta.get("examination") or "").strip()
        eml = (meta.get("email") or "").strip()
        extras = _register_extra(meta.get("extra_details") or {})
        if inst:
            has_inst = True
        if cls_sem:
            has_class = True
        if subj:
            has_subject = True
        if exam_hdr:
            has_exam_title = True
        if eml:
            has_email = True
        remark = (err.get("error_message") or "Processing failed").strip()
        has_remarks = True
        records.append(
            {
                "batch_seq": int(err.get("batch_seq") or (len(records) + idx_err + 10000)),
                "page_label": str(err.get("page_label") or meta.get("page_label") or "-"),
                "full_name": (err.get("full_name") or meta.get("full_name") or "").strip(),
                "roll_number": (err.get("roll_number") or meta.get("roll_number") or "").strip(),
                "institution": inst,
                "class_or_semester": cls_sem,
                "subject": subj,
                "examination": exam_hdr,
                "email": eml,
                "extras": extras,
                "set_code": (err.get("set_code") or meta.get("set_code") or "").strip(),
                "total_q": "",
                "correct": "",
                "wrong": "",
                "blank": "",
                "score": "",
                "max_marks": "",
                "accuracy": "",
                "status": "FAILED",
                "remark": remark,
            }
        )

    records.sort(key=lambda r: r["batch_seq"])

    headers = ["S.No", "PDF Page(s)", "Student Name", "Roll No / Student ID"]
    if has_inst:
        headers.append("Institution")
    if has_class:
        headers.append("Class / Semester")
    if has_subject:
        headers.append("Subject")
    if has_exam_title:
        headers.append("Sheet Examination")
    if has_email:
        headers.append("Email")
    for ek in extra_keys_order:
        headers.append(ek)
    headers.extend(["Paper Set", "Total Questions", "Correct", "Wrong", "Blank", "Score", "Max Marks", "Accuracy", "Status"])
    if has_remarks:
        headers.append("Remarks")

    rows: list[list] = []
    for serial, rec in enumerate(records, start=1):
        row: list = [serial, rec["page_label"], rec["full_name"], rec["roll_number"]]
        if has_inst:
            row.append(rec["institution"])
        if has_class:
            row.append(rec["class_or_semester"])
        if has_subject:
            row.append(rec["subject"])
        if has_exam_title:
            row.append(rec["examination"])
        if has_email:
            row.append(rec["email"])
        for ek in extra_keys_order:
            row.append(rec["extras"].get(ek, ""))
        row.extend(
            [
                rec["set_code"],
                rec["total_q"],
                rec["correct"],
                rec["wrong"],
                rec["blank"],
                rec["score"],
                rec["max_marks"],
                rec["accuracy"],
                rec["status"],
            ]
        )
        if has_remarks:
            row.append(rec["remark"])
        rows.append(row)

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Batch Results"
    ws.append(headers)
    _style_header_row(ws, 1, len(headers))
    for r in rows:
        ws.append(r)
    _auto_fit_columns(ws)

    buf = io.BytesIO()
    wb.save(buf)
    return headers, rows, buf.getvalue()


def generate_batch_excel_export(batch) -> dict:
    headers, rows, xlsx_bytes = build_batch_excel_payload(batch)
    fname = f"batch_{str(batch.id)[:8]}_results.xlsx"
    key = storage_service.generate_key(f"batches/{batch.id}", "xlsx")
    storage_service.write_bytes(key, xlsx_bytes)
    batch.excel_storage_key = key
    batch.excel_filename = fname
    batch.save(update_fields=["excel_storage_key", "excel_filename"])
    return {
        "headers": headers,
        "rows": rows,
        "excel_storage_key": key,
        "excel_filename": fname,
    }
