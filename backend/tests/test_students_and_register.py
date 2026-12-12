import io
import json
from decimal import Decimal
import openpyxl
import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from apps.accounts.models import RoleName
from apps.evaluations.models import GradingRun, GradingRunRevision
from apps.exams.models import AnswerKeyQuestion, AnswerKeyStatus, AnswerKeyVersion, Exam, ExamSet, MarkingScheme
from apps.students.models import StudentResultExport, StudentSubmission
from tests.helpers import make_text_pdf
from tests.test_ocr_and_scoring import _setup_user_client


@pytest.mark.django_db
def test_student_records_individual_batch_excel_register_and_correction_history():
    admin, c_admin, csrf_admin = _setup_user_client("reg_admin", [RoleName.SUPER_ADMIN])
    u1, c_u1, csrf_u1 = _setup_user_client("stu_owner", [RoleName.USER])
    u2, c_u2, csrf_u2 = _setup_user_client("other_user", [RoleName.USER])

    exam = Exam.objects.create(name="National Mock Exam", exam_date="2026-11-26", total_questions=3, created_by=admin)
    set_a = ExamSet.objects.create(exam=exam, set_code="A", total_questions=3)
    MarkingScheme.objects.create(
        exam=exam,
        scheme_name="Standard",
        correct_marks=Decimal("4.000"),
        incorrect_marks=Decimal("-1.000"),
        unanswered_marks=Decimal("0.000"),
        created_by=admin,
    )
    kv = AnswerKeyVersion.objects.create(exam_set=set_a, version_number=1, status=AnswerKeyStatus.PUBLISHED, approved_by=admin)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=1, accepted_answer_sets=[["A"]], is_verified=True)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=2, accepted_answer_sets=[["B"]], is_verified=True)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=3, accepted_answer_sets=[["C"]], is_verified=True)

    # Disallowed sensitive fields rejected
    r_bad_field = c_u1.post(
        "/api/v1/students",
        {"full_name": "Test", "roll_number": "R-0", "aadhaar": "1234-5678-9012"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_bad_field.status_code == 400
    assert r_bad_field.json()["error"]["code"] == "DISALLOWED_SENSITIVE_FIELD"

    # Individual submission with OCR metadata extraction & identity confirmation screen
    pdf1 = make_text_pdf(["Student Name: Priya Sharma", "Roll No: CS-101", "1 - A", "2 - B", "3 - D"])
    r_sub1 = c_u1.post(
        "/api/v1/submissions",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "HANDWRITTEN_SHEET",
            "full_name": "Priya Sharma",
            "roll_number": "CS-101",
            "institution": "ABC Institute",
            "class_or_semester": "Sem 6",
            "email": "priya@example.edu",
            "identity_confirmed": "false",
            "idempotency_key": "idem-priya-1",
            "file": SimpleUploadedFile("priya.pdf", pdf1, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_sub1.status_code == 202
    sub1_data = r_sub1.json()["data"]
    assert sub1_data["submission_status"] == "IDENTITY_CONFIRMATION_REQUIRED"

    # Idempotent retry returns same submission without duplicate
    r_idem = c_u1.post(
        "/api/v1/submissions",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "full_name": "Priya Sharma",
            "roll_number": "CS-101",
            "idempotency_key": "idem-priya-1",
            "file": SimpleUploadedFile("priya.pdf", pdf1, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_idem.status_code == 200
    assert r_idem.json()["data"]["id"] == sub1_data["id"]

    # Unauthorized user cannot access Priya's student record or submission
    assert c_u2.get(f"/api/v1/students/{sub1_data['student_id']}").status_code == 403
    assert c_u2.get(f"/api/v1/submissions/{sub1_data['id']}/status").status_code == 403

    # Cannot evaluate before student identity confirmed
    r_unconf = c_u1.post(
        "/api/v1/evaluations",
        {"document_id": sub1_data["uploaded_document_id"]},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_unconf.status_code == 400
    assert r_unconf.json()["error"]["code"] == "STUDENT_IDENTITY_UNCONFIRMED"

    # Confirm student details on confirmation screen
    r_conf = c_u1.post(
        f"/api/v1/submissions/{sub1_data['id']}/confirm-identity",
        {"full_name": "Priya Sharma", "roll_number": "CS-101", "institution": "ABC Institute"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_conf.status_code == 200
    assert r_conf.json()["data"]["identity_confirmed"] is True

    # Evaluate and finalize individual submission -> +4 +4 -1 = 7.000
    ev1 = c_u1.post(
        "/api/v1/evaluations",
        {"document_id": sub1_data["uploaded_document_id"]},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    ).json()["data"]
    fin1 = c_u1.post(f"/api/v1/evaluations/{ev1['id']}/finalize", {}, format="json", HTTP_X_CSRFTOKEN=csrf_u1).json()["data"]
    assert fin1["status"] == "FINALIZED"
    assert fin1["serial_number"] == 1

    # Duplicate non-failed submission for same student+exam is blocked
    r_dup = c_u1.post(
        "/api/v1/submissions",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "full_name": "Priya Sharma",
            "roll_number": "CS-101",
            "institution": "ABC Institute",
            "file": SimpleUploadedFile("priya2.pdf", pdf1, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_dup.status_code == 409

    # Batch submission: 2 valid PDFs + 1 corrupt PDF (failure must NOT abort remaining students)
    mail.outbox.clear()
    pdf_rahul = make_text_pdf(["1 - A", "2 - B", "3 - C"])
    pdf_neha = make_text_pdf(["1 - A", "2 - D", "3 - C"])
    manifest = [
        {"full_name": "Rahul Verma", "roll_number": "CS-102", "institution": "ABC Institute", "identity_confirmed": True},
        {"full_name": "Corrupt Student", "roll_number": "CS-103", "institution": "ABC Institute", "identity_confirmed": True},
        {"full_name": "Neha Singh", "roll_number": "CS-104", "institution": "XYZ College", "identity_confirmed": True},
    ]
    r_batch = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "HANDWRITTEN_SHEET",
            "manifest": json.dumps(manifest),
            "files": [
                SimpleUploadedFile("rahul.pdf", pdf_rahul, content_type="application/pdf"),
                SimpleUploadedFile("broken.pdf", b"%PDF-1.4\nbroken", content_type="application/pdf"),
                SimpleUploadedFile("neha.pdf", pdf_neha, content_type="application/pdf"),
            ],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_batch.status_code == 202
    batch_id = r_batch.json()["data"]["batch_id"]

    b_status = c_admin.get(f"/api/v1/admin/batches/{batch_id}/status").json()["data"]
    assert b_status["status"] == "COMPLETED_WITH_ERRORS"
    assert b_status["completed_count"] == 2
    assert b_status["failed_count"] == 1

    # Admin email notifications dispatched without confidential records attached
    assert len(mail.outbox) >= 1
    assert all(len(m.attachments) == 0 for m in mail.outbox)
    assert any("National Mock Exam" in m.subject for m in mail.outbox)

    # Centralized register contains exactly 3 finalized rows (Priya, Rahul, Neha), unique serials 1, 2, 3
    reg_res = c_admin.get(f"/api/v1/admin/exams/{exam.id}/student-results").json()["data"]
    assert reg_res["record_count"] == 3
    assert [r["serial_number"] for r in reg_res["results"]] == [1, 2, 3]
    assert [r["roll_number"] for r in reg_res["results"]] == ["CS-101", "CS-102", "CS-104"]

    # Normal user cannot download admin Excel register
    assert c_u1.get(f"/api/v1/admin/exams/{exam.id}/export/excel").status_code == 403

    # Admin downloads Excel register and verifies all 17 exact columns & rows
    r_xlsx = c_admin.get(f"/api/v1/admin/exams/{exam.id}/export/excel")
    assert r_xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
    ws = wb.active
    assert ws is not None
    headers = [cell.value for cell in ws[1]]
    assert headers == [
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
    assert ws.max_row == 4  # 1 header + 3 finalized students

    # PDF summary export & export detail / notify endpoints work
    assert c_admin.get(f"/api/v1/admin/exams/{exam.id}/export/pdf").status_code == 200
    latest_export = StudentResultExport.objects.filter(exam=exam).order_by("-export_version").first()
    r_exp = c_admin.get(f"/api/v1/admin/exports/{latest_export.id}").json()["data"]
    assert r_exp["record_count"] == 3
    assert c_admin.post(f"/api/v1/admin/exports/{latest_export.id}/notify", {}, format="json", HTTP_X_CSRFTOKEN=csrf_admin).status_code == 200

    # Correcting a finalized evaluation preserves history and updates single logical record without duplicating!
    r_corr = c_admin.patch(
        f"/api/v1/documents/{sub1_data['uploaded_document_id']}/answers/3",
        {"corrected_options": ["C"], "correction_reason": "Post-review verification fixed Q3"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_corr.status_code == 200
    run1 = GradingRun.objects.get(id=ev1["id"])
    assert run1.total_marks == Decimal("12.000")
    assert run1.serial_number == 1
    assert GradingRunRevision.objects.filter(grading_run=run1).count() == 1
    assert GradingRun.objects.filter(exam=exam, status="FINALIZED").count() == 3


@pytest.mark.django_db
def test_merged_multi_student_pdf_splitting_and_mixed_set_scoring():
    import pymupdf
    from django.core.files.uploadedfile import SimpleUploadedFile
    from rest_framework.test import APIClient
    from apps.accounts.models import AccountStatus, DeviceStatus, RoleName, User, UserRole
    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    from apps.exams.models import AnswerKeyQuestion, AnswerKeyStatus, AnswerKeyVersion, Exam, ExamSet, MarkingScheme
    from tests.helpers import VirtualWebAuthnDevice, authenticate_client_with_csrf, make_omr_bubble_pdf, make_text_pdf

    admin = User.objects.create_user(username="merge_admin", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=admin, role_name=RoleName.SUPER_ADMIN)
    vd = VirtualWebAuthnDevice()
    _, ch, opts = build_webauthn_registration_options(admin, "Admin Key", "198.51.100.88")
    d = verify_and_store_webauthn_registration(
        user=admin, challenge_token=ch, credential_payload=vd.register(opts), device_label="Admin Key", source_ip="198.51.100.88"
    )
    d.device_status = DeviceStatus.APPROVED
    d.save()
    c_admin = APIClient()
    _, csrf_admin = authenticate_client_with_csrf(c_admin, admin, vd, ip="198.51.100.88")

    exam = Exam.objects.create(
        name="Merged Sheet Exam",
        exam_date="2026-12-09",
        total_questions=4,
        created_by=admin,
    )
    set_a = ExamSet.objects.create(exam=exam, set_code="A", total_questions=4)
    set_b = ExamSet.objects.create(exam=exam, set_code="B", total_questions=4)
    MarkingScheme.objects.create(
        exam=exam,
        scheme_name="Standard",
        correct_marks=Decimal("4.000"),
        incorrect_marks=Decimal("-1.000"),
        unanswered_marks=Decimal("0.000"),
        is_active=True,
    )
    for es, ans_map in [
        (set_a, {1: "B", 2: "C", 3: "D", 4: "A"}),
        (set_b, {1: "A", 2: "A", 3: "A", 4: "A"}),
    ]:
        kv = AnswerKeyVersion.objects.create(
            exam_set=es, version_number=1, status=AnswerKeyStatus.PUBLISHED, approved_by=admin
        )
        for q, opt in ans_map.items():
            AnswerKeyQuestion.objects.create(
                answer_key_version=kv, question_number=q, accepted_answer_sets=[[opt]], is_verified=True
            )

    # Merged 4-page PDF containing 3 students (Student 1 = 1 page Set A tabular, Student 2 = 1 page Set B, Student 3 = 2 pages Set A)
    pages_raw = [
        make_text_pdf(["STUDENT NAME", "ROLL NUMBER", "Aarav Sharma", "260101", "PAPER SET A", "01 - B", "02 - C", "03 - D", "04 - A"]),
        make_text_pdf(["STUDENT NAME", "ROLL NUMBER", "Priya Das", "260102", "PAPER SET B", "01 - A", "02 - B", "03 - A", "04 - A"]),
        make_text_pdf(["STUDENT NAME", "ROLL NUMBER", "Rohan Sen", "260103", "PAPER SET A", "01 - B", "02 - C"]),
        make_text_pdf(["03 - D", "04 - A"]),
    ]
    doc_merged = pymupdf.open()
    for raw in pages_raw:
        src = pymupdf.open(stream=raw, filetype="pdf")
        doc_merged.insert_pdf(src)
        src.close()
    merged_bytes = doc_merged.tobytes(deflate=True)
    doc_merged.close()

    r_batch = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "split_merged_pdf": "auto",
            "auto_finalize": "true",
            "manifest": '[{"full_name":"merged_placeholder","roll_number":"ROLL-6134-1","identity_confirmed":true}]',
            "files": [SimpleUploadedFile("merged_3students.pdf", merged_bytes, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_batch.status_code == 202
    batch_id = r_batch.json()["data"]["batch_id"]
    b_res = c_admin.get(f"/api/v1/admin/batches/{batch_id}/status").json()["data"]
    assert b_res["total_count"] == 3
    assert b_res["completed_count"] == 3
    assert b_res["failed_count"] == 0

    by_roll = {s["roll_number"]: s for s in b_res["submissions"]}
    assert set(by_roll.keys()) == {"260101", "260102", "260103"}
    assert by_roll["260101"]["student_name"] == "Aarav Sharma"
    assert by_roll["260101"]["set_code"] == "A"
    assert by_roll["260101"]["total_marks"] == "16.000"
    assert by_roll["260102"]["student_name"] == "Priya Das"
    assert by_roll["260102"]["set_code"] == "B"
    assert by_roll["260102"]["total_marks"] == "11.000"  # 3 right (+12) - 1 wrong (-1)
    assert by_roll["260103"]["student_name"] == "Rohan Sen"
    assert by_roll["260103"]["total_marks"] == "16.000"

    # Headerless multi-page OMR PDF split with split_merged_pdf="per_page"
    omr1 = make_omr_bubble_pdf({1: ["B"], 2: ["C"], 3: ["D"], 4: ["A"]}, total_questions=4)
    omr2 = make_omr_bubble_pdf({1: ["A"], 2: ["C"], 3: ["D"], 4: ["A"]}, total_questions=4)
    doc_omr_merged = pymupdf.open()
    for raw in (omr1, omr2):
        src = pymupdf.open(stream=raw, filetype="pdf")
        doc_omr_merged.insert_pdf(src)
        src.close()
    omr_merged_bytes = doc_omr_merged.tobytes(deflate=True)
    doc_omr_merged.close()

    r_per_page = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "split_merged_pdf": "per_page",
            "auto_finalize": "true",
            "manifest": '[{"full_name":"omr_pack","roll_number":"PACK-01","identity_confirmed":true}]',
            "files": [SimpleUploadedFile("omr_pack.pdf", omr_merged_bytes, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_per_page.status_code == 202
    pp_res = c_admin.get(f"/api/v1/admin/batches/{r_per_page.json()['data']['batch_id']}/status").json()["data"]
    assert pp_res["total_count"] == 2
    assert pp_res["completed_count"] == 2
    by_pp_roll = {s["roll_number"]: s for s in pp_res["submissions"]}
    assert by_pp_roll["PACK-01-P1"]["total_marks"] == "16.000"
    assert by_pp_roll["PACK-01-P2"]["total_marks"] == "11.000"


@pytest.mark.django_db
def test_multiple_marks_auto_marked_wrong_when_enabled_and_paused_when_disabled():
    from django.core.files.uploadedfile import SimpleUploadedFile
    from rest_framework.test import APIClient
    from apps.accounts.models import AccountStatus, DeviceStatus, RoleName, User, UserRole
    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    from apps.documents.models import RecognizedAnswer
    from apps.evaluations.models import GradingItem, GradingRun
    from apps.exams.models import (
        AnswerKeyQuestion,
        AnswerKeyStatus,
        AnswerKeyVersion,
        Exam,
        ExamSet,
        MarkingScheme,
        MultipleSelectionPolicy,
    )
    from tests.helpers import VirtualWebAuthnDevice, authenticate_client_with_csrf, make_omr_bubble_pdf

    admin = User.objects.create_user(username="multi_wrong_admin", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=admin, role_name=RoleName.SUPER_ADMIN)
    vd = VirtualWebAuthnDevice()
    _, ch, opts = build_webauthn_registration_options(admin, "Admin Key", "198.51.100.77")
    d = verify_and_store_webauthn_registration(
        user=admin, challenge_token=ch, credential_payload=vd.register(opts), device_label="Admin Key", source_ip="198.51.100.77"
    )
    d.device_status = DeviceStatus.APPROVED
    d.save()
    c_admin = APIClient()
    _, csrf_admin = authenticate_client_with_csrf(c_admin, admin, vd, ip="198.51.100.77")

    exam = Exam.objects.create(name="Multi Wrong Exam", exam_date="2026-12-09", total_questions=4, created_by=admin)
    set_a = ExamSet.objects.create(exam=exam, set_code="A", total_questions=4)
    MarkingScheme.objects.create(
        exam=exam,
        scheme_name="Single Correct",
        correct_marks=Decimal("4.000"),
        incorrect_marks=Decimal("-1.000"),
        unanswered_marks=Decimal("0.000"),
        multiple_selection_policy=MultipleSelectionPolicy.INCORRECT,
        is_active=True,
    )
    kv = AnswerKeyVersion.objects.create(exam_set=set_a, version_number=1, status=AnswerKeyStatus.PUBLISHED, approved_by=admin)
    for q, opt in [(1, "A"), (2, "B"), (3, "C"), (4, "D")]:
        AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=q, accepted_answer_sets=[[opt]], is_verified=True)

    # Q1=A (+4), Q2=A,B (-1 wrong), Q3=C,D (-1 wrong), Q4=blank (0) -> total 2.000
    omr_multi = make_omr_bubble_pdf({1: ["A"], 2: ["A", "B"], 3: ["C", "D"], 4: []}, total_questions=4)

    # 1) Enabled (default): auto-accepts MULTIPLE_MARKS and scores them as wrong immediately
    r_auto = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "multiple_marks_as_wrong": "true",
            "auto_finalize": "true",
            "manifest": '[{"full_name":"Student Multi Auto","roll_number":"MW-01","identity_confirmed":true}]',
            "files": [SimpleUploadedFile("mw1.pdf", omr_multi, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_auto.status_code == 202
    b_auto = c_admin.get(f"/api/v1/admin/batches/{r_auto.json()['data']['batch_id']}/status").json()["data"]
    assert b_auto["status"] == "COMPLETED"
    assert b_auto["completed_count"] == 1
    assert b_auto["pending_review_count"] == 0
    sub_auto = b_auto["submissions"][0]
    assert sub_auto["submission_status"] == "FINALIZED"
    assert sub_auto["total_marks"] == "2.000"

    run = GradingRun.objects.get(id=sub_auto["evaluation_id"])
    assert run.correct_count == 1
    assert run.incorrect_count == 2
    assert run.unanswered_count == 1
    items_by_q = {gi.question_number: gi for gi in GradingItem.objects.filter(grading_run=run)}
    assert items_by_q[2].result_status == "MULTIPLE_OPTIONS"
    assert items_by_q[2].awarded_marks == Decimal("-1.000")
    assert items_by_q[3].result_status == "MULTIPLE_OPTIONS"
    assert items_by_q[3].awarded_marks == Decimal("-1.000")

    ra_q2 = RecognizedAnswer.objects.get(document_id=sub_auto["uploaded_document_id"], question_number=2)
    assert ra_q2.detection_status == "MULTIPLE_MARKS"
    assert ra_q2.review_status == "AUTO_ACCEPTED"
    assert "AUTO_PENALIZED_MULTIPLE_MARKS" in ra_q2.anomaly_flags

    # 2) Disabled: still pauses in MANUAL_REVIEW, and re-running OCR with multiple_marks_as_wrong resolves it
    r_man = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "multiple_marks_as_wrong": "false",
            "auto_finalize": "true",
            "manifest": '[{"full_name":"Student Multi Manual","roll_number":"MW-02","identity_confirmed":true}]',
            "files": [SimpleUploadedFile("mw2.pdf", omr_multi, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_man.status_code == 202
    b_man = c_admin.get(f"/api/v1/admin/batches/{r_man.json()['data']['batch_id']}/status").json()["data"]
    assert b_man["status"] == "PENDING_REVIEW"
    assert b_man["pending_review_count"] == 1
    doc_man_id = b_man["submissions"][0]["uploaded_document_id"]
    assert b_man["submissions"][0]["submission_status"] == "MANUAL_REVIEW"

    r_reproc = c_admin.post(
        f"/api/v1/documents/{doc_man_id}/process",
        {"multiple_marks_as_wrong": True},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_reproc.status_code == 202
    r_ev = c_admin.post(
        "/api/v1/evaluations",
        {"document_id": doc_man_id},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_ev.status_code == 201
    assert r_ev.json()["data"]["total_marks"] == "2.000"


@pytest.mark.django_db
def test_batch_over_10_pages_headless_excel_export_with_exact_sheet_details_and_individual_autoscore():
    import pymupdf
    from django.core.files.uploadedfile import SimpleUploadedFile
    from rest_framework.test import APIClient
    from apps.accounts.models import AccountStatus, DeviceStatus, RoleName, User, UserRole
    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    from apps.exams.models import (
        AnswerKeyQuestion,
        AnswerKeyStatus,
        AnswerKeyVersion,
        Exam,
        ExamSet,
        MarkingScheme,
        MultipleSelectionPolicy,
    )
    from tests.helpers import VirtualWebAuthnDevice, authenticate_client_with_csrf, make_text_pdf

    admin = User.objects.create_user(username="batch_xlsx_admin", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=admin, role_name=RoleName.SUPER_ADMIN)
    vd = VirtualWebAuthnDevice()
    _, ch, opts = build_webauthn_registration_options(admin, "Admin Key", "198.51.100.91")
    d = verify_and_store_webauthn_registration(
        user=admin, challenge_token=ch, credential_payload=vd.register(opts), device_label="Admin Key", source_ip="198.51.100.91"
    )
    d.device_status = DeviceStatus.APPROVED
    d.save()
    c_admin = APIClient()
    _, csrf_admin = authenticate_client_with_csrf(c_admin, admin, vd, ip="198.51.100.91")

    exam = Exam.objects.create(name="Batch Excel Exam", exam_date="2026-12-11", total_questions=4, created_by=admin)
    set_a = ExamSet.objects.create(exam=exam, set_code="A", total_questions=4)
    set_b = ExamSet.objects.create(exam=exam, set_code="B", total_questions=4)
    MarkingScheme.objects.create(
        exam=exam,
        scheme_name="Standard",
        correct_marks=Decimal("4.000"),
        incorrect_marks=Decimal("-1.000"),
        unanswered_marks=Decimal("0.000"),
        multiple_selection_policy=MultipleSelectionPolicy.INCORRECT,
        is_active=True,
    )
    for es, ans_map in [
        (set_a, {1: "B", 2: "C", 3: "D", 4: "A"}),
        (set_b, {1: "A", 2: "A", 3: "A", 4: "A"}),
    ]:
        kv = AnswerKeyVersion.objects.create(
            exam_set=es, version_number=1, status=AnswerKeyStatus.PUBLISHED, approved_by=admin
        )
        for q, opt in ans_map.items():
            AnswerKeyQuestion.objects.create(
                answer_key_version=kv, question_number=q, accepted_answer_sets=[[opt]], is_verified=True
            )

    # 1) Individual upload auto-scores immediately when identity_confirmed=true
    ind_pdf = make_text_pdf(["1 - B", "2 - C", "3 - D", "4 - A"])
    r_ind = c_admin.post(
        "/api/v1/submissions",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "full_name": "Solo Candidate",
            "roll_number": "SOLO-01",
            "identity_confirmed": "true",
            "file": SimpleUploadedFile("solo.pdf", ind_pdf, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_ind.status_code == 202
    assert r_ind.json()["data"]["submission_status"] == "FINALIZED"
    assert r_ind.json()["data"]["total_marks"] == "16.000"

    # 2) Headless 12-page batch PDF (>10 pages!) without manifest
    doc_12 = pymupdf.open()
    for p_num in range(1, 13):
        if p_num <= 6:
            set_lbl = "B" if p_num % 2 == 0 else "A"
            lines = [
                f"Student Name: Student {p_num}",
                f"Roll No: R10{p_num}",
                f"Institution: Inst {p_num}",
                "Subject: Physics",
                f"Branch: CSE",
                f"Paper Set: {set_lbl}",
                "1 - A" if set_lbl == "B" else "1 - B",
                "2 - A" if set_lbl == "B" else "2 - C",
                "3 - A" if set_lbl == "B" else "3 - D",
                "4 - A",
            ]
        else:
            # No Student Name printed (like mergeed.pdf), only Student ID + Question paper Set
            lines = [
                "MCQ STUDENT ANSWER SHEET — SET A",
                f"Student ID: SID-{p_num}",
                "Question paper: SET A | Total questions: 4",
                "1 - B",
                "2 - C",
                "3 - A",
                "4 - A",
            ]
        src = pymupdf.open(stream=make_text_pdf(lines), filetype="pdf")
        doc_12.insert_pdf(src)
        src.close()
    batch_12_bytes = doc_12.tobytes(deflate=True)
    doc_12.close()

    r_batch = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "split_merged_pdf": "auto",
            "auto_finalize": "true",
            "files": [SimpleUploadedFile("merged_12p.pdf", batch_12_bytes, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_batch.status_code == 202
    b_data = r_batch.json()["data"]
    batch_id = b_data["batch_id"]
    assert b_data["total_count"] == 12
    assert b_data["completed_count"] == 12
    assert b_data["failed_count"] == 0
    assert b_data["excel_download_url"] == f"/api/v1/admin/batches/{batch_id}/export/excel"

    headers = b_data["excel_headers"]
    assert "Student Name" in headers
    assert "Roll No / Student ID" in headers
    assert "Institution" in headers
    assert "Subject" in headers
    assert "Branch" in headers
    assert "Email" not in headers  # Only columns present on sheets are included

    rows = b_data["excel_rows"]
    assert len(rows) == 12
    name_idx = headers.index("Student Name")
    roll_idx = headers.index("Roll No / Student ID")
    score_idx = headers.index("Score")
    set_idx = headers.index("Paper Set")

    assert rows[0][name_idx] == "Student 1"
    assert rows[0][roll_idx] == "R101"
    assert rows[0][set_idx] == "A"
    assert rows[0][score_idx] == 16.0

    assert rows[1][name_idx] == "Student 2"
    assert rows[1][set_idx] == "B"
    assert rows[1][score_idx] == 16.0

    # Pages 7..12 had NO Student Name on the sheet -> must remain empty string "", never filename placeholder
    assert rows[6][name_idx] == ""
    assert rows[6][roll_idx] == "SID-7"
    assert rows[6][score_idx] == 11.0  # 3 right (+12) - 1 wrong (-1)

    # Batch Excel download endpoint returns ONLY the 12 batch rows (excluding SOLO-01!)
    r_xlsx = c_admin.get(b_data["excel_download_url"])
    assert r_xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
    ws = wb.active
    assert ws is not None
    assert ws.max_row == 13  # 1 header + 12 batch students
    rolls_in_xlsx = [ws.cell(row=r, column=roll_idx + 1).value for r in range(2, 14)]
    assert "SOLO-01" not in rolls_in_xlsx
    assert rolls_in_xlsx[:2] == ["R101", "R102"]
    assert rolls_in_xlsx[6] == "SID-7"

    # Re-running same file with replace_existing=true cleanly replaces & re-generates batch Excel
    r_rep = c_admin.post(
        "/api/v1/submissions/batch",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(set_a.id),
            "document_type": "PRINTED_SHEET",
            "split_merged_pdf": "auto",
            "replace_existing": "true",
            "files": [SimpleUploadedFile("merged_12p.pdf", batch_12_bytes, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_rep.status_code == 202
    assert r_rep.json()["data"]["completed_count"] == 12
