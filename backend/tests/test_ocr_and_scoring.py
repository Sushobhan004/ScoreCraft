from decimal import Decimal
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from apps.accounts.models import AccountStatus, DeviceStatus, RoleName, SecurityAlert, User, UserRole
from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
from apps.documents.models import RecognizedAnswer, ReviewStatus
from apps.evaluations.scoring import evaluate_document, finalize_grading_run
from apps.exams.models import (
    AnswerKeyQuestion,
    AnswerKeyStatus,
    AnswerKeyVersion,
    Exam,
    ExamSet,
    MarkingScheme,
    MultipleSelectionPolicy,
    QuestionMarkingOverride,
)
from apps.ocr.processor import calibrate_confidence, evaluate_calibration_metrics
from tests.helpers import (
    VirtualWebAuthnDevice,
    authenticate_client_with_csrf,
    make_omr_bubble_pdf,
    make_text_pdf,
)


def _setup_user_client(username: str, roles: list[str], ip: str = "198.51.100.30"):
    u = User.objects.create_user(username=username, password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    for r in roles:
        UserRole.objects.create(user=u, role_name=r)
    vd = VirtualWebAuthnDevice()
    _, ch, opts = build_webauthn_registration_options(u, f"{username}-key", ip)
    dev = verify_and_store_webauthn_registration(
        user=u, challenge_token=ch, credential_payload=vd.register(opts), device_label=f"{username}-key", source_ip=ip
    )
    dev.device_status = DeviceStatus.APPROVED
    dev.save()
    c = APIClient()
    _, csrf = authenticate_client_with_csrf(c, u, vd, ip=ip)
    return u, c, csrf


@pytest.mark.django_db
def test_pdf_validation_rejects_corrupt_renamed_oversized_and_malicious_pdfs():
    admin, c_admin, csrf = _setup_user_client("doc_admin", [RoleName.SUPER_ADMIN])

    # Invalid file renamed as .pdf
    f_fake = SimpleUploadedFile("fake.pdf", b"NOT A REAL PDF FILE", content_type="application/pdf")
    r1 = c_admin.post("/api/v1/documents", {"file": f_fake}, format="multipart", HTTP_X_CSRFTOKEN=csrf)
    assert r1.status_code == 400
    assert r1.json()["error"]["code"] == "INVALID_FILE_SIGNATURE"

    # Corrupt PDF
    f_corrupt = SimpleUploadedFile("corrupt.pdf", b"%PDF-1.4\nbad-content-no-eof", content_type="application/pdf")
    r2 = c_admin.post("/api/v1/documents", {"file": f_corrupt}, format="multipart", HTTP_X_CSRFTOKEN=csrf)
    assert r2.status_code == 400
    assert r2.json()["error"]["code"] == "CORRUPT_PDF"

    # Exceeding 10 pages
    big_pdf = make_text_pdf(["1 - A"], num_pages=11)
    f_big = SimpleUploadedFile("eleven.pdf", big_pdf, content_type="application/pdf")
    r3 = c_admin.post("/api/v1/documents", {"file": f_big}, format="multipart", HTTP_X_CSRFTOKEN=csrf)
    assert r3.status_code == 400
    assert r3.json()["error"]["code"] == "PAGE_LIMIT_EXCEEDED"

    # Malicious JS PDF triggers SecurityAlert
    mal_pdf = make_text_pdf(["1 - A"]) + b"\n/JavaScript (app.alert(1))\n"
    f_mal = SimpleUploadedFile("mal.pdf", mal_pdf, content_type="application/pdf")
    r4 = c_admin.post("/api/v1/documents", {"file": f_mal}, format="multipart", HTTP_X_CSRFTOKEN=csrf)
    assert r4.status_code == 400
    assert r4.json()["error"]["code"] == "SECURITY_SCAN_REJECTED"
    assert SecurityAlert.objects.filter(event_type="SUSPICIOUS_DOCUMENT_UPLOAD").exists()


@pytest.mark.django_db
def test_omr_bubble_recognition_handwriting_review_and_key_immutability():
    admin, c_admin, csrf_admin = _setup_user_client("exam_admin", [RoleName.SUPER_ADMIN])
    user1, c_u1, csrf_u1 = _setup_user_client("student_u1", [RoleName.USER])
    user2, c_u2, csrf_u2 = _setup_user_client("student_u2", [RoleName.USER])

    # Admin creates exam with 4 questions
    r_ex = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Physics Midterm",
            "exam_date": "2026-11-26",
            "total_questions": 4,
            "available_sets": ["A", "B"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_ex.status_code == 201
    exam_data = r_ex.json()["data"]
    exam_id = exam_data["id"]
    set_a_id = [s["id"] for s in exam_data["sets"] if s["set_code"] == "A"][0]

    # Upload & parse official answer-key PDF
    key_pdf = make_text_pdf(["1 - A", "2 - B", "3 - C", "4 - D"])
    r_key = c_admin.post(
        f"/api/v1/admin/exams/{exam_id}/answer-keys",
        {"exam_set_id": set_a_id, "file": SimpleUploadedFile("key.pdf", key_pdf, content_type="application/pdf")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_key.status_code == 201
    key_id = r_key.json()["data"]["id"]
    assert c_admin.post(f"/api/v1/admin/answer-keys/{key_id}/parse", {}, format="json", HTTP_X_CSRFTOKEN=csrf_admin).status_code == 202

    # Admin checks preview and publishes
    r_prev = c_admin.get(f"/api/v1/admin/answer-keys/{key_id}/preview")
    assert len(r_prev.json()["data"]["questions"]) == 4
    assert c_admin.post(
        f"/api/v1/admin/answer-keys/{key_id}/publish",
        {"confirm_all_verified": True},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    ).status_code == 200

    # Published answer key is immutable
    r_mut = c_admin.patch(
        f"/api/v1/admin/answer-keys/{key_id}/questions/1",
        {"accepted_answers": ["D"]},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_mut.status_code == 409
    assert r_mut.json()["error"]["code"] == "PUBLISHED_KEY_IMMUTABLE"

    # Printed OMR bubble sheet upload (Q1=A, Q2=B, Q3=blank, Q4=A&D multiple!)
    omr_pdf = make_omr_bubble_pdf({1: ["A"], 2: ["B"], 3: [], 4: ["A", "D"]}, total_questions=4)
    r_up = c_u1.post(
        "/api/v1/documents",
        {
            "exam_id": exam_id,
            "exam_set_id": set_a_id,
            "document_type": "PRINTED_SHEET",
            "file": SimpleUploadedFile("omr.pdf", omr_pdf, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_up.status_code == 201
    doc_id = r_up.json()["data"]["id"]

    # Another user cannot access user1's document
    assert c_u2.get(f"/api/v1/documents/{doc_id}").status_code == 403

    # Process page 1 explicitly
    r_proc = c_u1.post(
        f"/api/v1/documents/{doc_id}/process",
        {"selected_pages": [1]},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_proc.status_code == 202

    # Inspect extracted answers: Q1=[A], Q2=[B], Q3=[] blank AUTO_ACCEPTED, Q4=[A,D] NEEDS_REVIEW
    ans = c_u1.get(f"/api/v1/documents/{doc_id}/answers").json()["data"]
    by_q = {a["question_number"]: a for a in ans}
    assert by_q[1]["extracted_options"] == ["A"]
    assert by_q[2]["extracted_options"] == ["B"]
    assert by_q[3]["extracted_options"] == [] and by_q[3]["is_blank"] is True
    assert set(by_q[4]["extracted_options"]) == {"A", "D"}
    assert by_q[4]["review_status"] == "NEEDS_REVIEW"

    # Refuses evaluation while Q4 is NEEDS_REVIEW
    r_eval_blocked = c_u1.post("/api/v1/evaluations", {"document_id": doc_id}, format="json", HTTP_X_CSRFTOKEN=csrf_u1)
    assert r_eval_blocked.status_code == 400
    assert r_eval_blocked.json()["error"]["code"] == "UNRESOLVED_RECOGNITION_ERRORS"

    # Crop image endpoint works for reviewer inspection
    r_crop = c_u1.get(f"/api/v1/documents/{doc_id}/pages/1/crop?question_number=4")
    assert r_crop.status_code == 200
    assert r_crop["Content-Type"] == "image/png"

    # Confirm Q4 as multiple marks ["A", "D"] with audit reason -> becomes READY_FOR_SCORING
    r_fix = c_u1.patch(
        f"/api/v1/documents/{doc_id}/answers/4",
        {"corrected_options": ["A", "D"], "correction_reason": "Double bubbled by candidate"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_u1,
    )
    assert r_fix.status_code == 200

    # Now evaluate -> Q1(+4) + Q2(+4) + Q3(0) + Q4(-1 multiple) = 7.000 / 16.000
    r_eval = c_u1.post("/api/v1/evaluations", {"document_id": doc_id}, format="json", HTTP_X_CSRFTOKEN=csrf_u1)
    assert r_eval.status_code == 201
    ev_data = r_eval.json()["data"]
    assert Decimal(ev_data["total_marks"]) == Decimal("7.000")
    assert Decimal(ev_data["maximum_marks"]) == Decimal("16.000")

    # User2 cannot download user1's report
    assert c_u2.get(f"/api/v1/evaluations/{ev_data['id']}/report.pdf").status_code == 403
    assert c_u1.get(f"/api/v1/evaluations/{ev_data['id']}/report.pdf").status_code == 200
    assert c_u1.get(f"/api/v1/evaluations/{ev_data['id']}/report.xlsx").status_code == 200


@pytest.mark.django_db
def test_handwritten_list_parsing_and_advanced_decimal_scoring_rules():
    admin, c_admin, csrf = _setup_user_client("score_admin", [RoleName.SUPER_ADMIN])
    exam = Exam.objects.create(name="Adv Math", exam_date="2026-11-26", total_questions=5, created_by=admin)
    exam_set = ExamSet.objects.create(exam=exam, set_code="A", total_questions=5)
    scheme = MarkingScheme.objects.create(
        exam=exam,
        scheme_name="Section + Multi + Decimal",
        correct_marks=Decimal("2.500"),
        incorrect_marks=Decimal("-0.500"),
        unanswered_marks=Decimal("0.000"),
        multiple_selection_policy=MultipleSelectionPolicy.PARTIAL_CREDIT,
        section_rules={"SEC-B": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"}},
        version=1,
        created_by=admin,
    )
    QuestionMarkingOverride.objects.create(
        marking_scheme=scheme,
        question_number=2,
        correct_marks=Decimal("5.000"),
        incorrect_marks=Decimal("-2.000"),
        unanswered_marks=Decimal("0.000"),
        override_reason="High weightage item",
    )

    kv = AnswerKeyVersion.objects.create(exam_set=exam_set, version_number=1, status=AnswerKeyStatus.PUBLISHED, approved_by=admin)
    # Q1: multiple valid alternatives A or B
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=1, accepted_answer_sets=[["A"], ["B"]], is_verified=True)
    # Q2: override (+5/-2)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=2, accepted_answer_sets=[["C"]], is_verified=True)
    # Q3: multi-select A & C (partial credit)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=3, accepted_answer_sets=[["A", "C"]], is_verified=True)
    # Q4: SEC-B (+4/-1)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=4, accepted_answer_sets=[["D"]], section_id="SEC-B", is_verified=True)
    # Q5: Dropped (EXCLUDE)
    AnswerKeyQuestion.objects.create(answer_key_version=kv, question_number=5, accepted_answer_sets=[["A"]], is_dropped=True, is_verified=True)

    hw_pdf = make_text_pdf(["1 - B", "2 - A/C", "3 - A", "4 - D", "5 - B", "99 - A"])
    r_up = c_admin.post(
        "/api/v1/documents",
        {
            "exam_id": str(exam.id),
            "exam_set_id": str(exam_set.id),
            "document_type": "HANDWRITTEN_SHEET",
            "file": SimpleUploadedFile("hw.pdf", hw_pdf, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    doc_id = r_up.json()["data"]["id"]
    c_admin.post(f"/api/v1/documents/{doc_id}/process", {}, format="json", HTTP_X_CSRFTOKEN=csrf)

    ans = {a["question_number"]: a for a in c_admin.get(f"/api/v1/documents/{doc_id}/answers").json()["data"]}
    assert ans[2]["review_status"] == "NEEDS_REVIEW"  # A/C ambiguous
    assert ans[99]["review_status"] == "INVALID_QUESTION"  # out of range

    # Fix Q2 -> C, remove/confirm invalid Q99
    c_admin.patch(f"/api/v1/documents/{doc_id}/answers/2", {"corrected_options": ["C"], "correction_reason": "Clear C"}, format="json", HTTP_X_CSRFTOKEN=csrf)
    RecognizedAnswer.objects.filter(document_id=doc_id, question_number=99).delete()

    from apps.documents.models import UploadedDocument
    doc = UploadedDocument.objects.get(id=doc_id)
    run1 = evaluate_document(document=doc, actor_user=admin)
    # Q1(+2.5) + Q2(+5.0) + Q3(1.25 partial of 2.5) + Q4(+4.0) + Q5(0 dropped) = 12.750 / 14.000
    assert run1.total_marks == Decimal("12.750")
    assert run1.maximum_marks == Decimal("14.000")

    # Reproducibility: re-evaluating produces identical Decimal marks
    run2 = evaluate_document(document=doc, actor_user=admin)
    assert run2.total_marks == run1.total_marks

    # Calibration curve sanity
    cal = calibrate_confidence(0.85, "HANDWRITING_OCR")
    assert 0.5 < cal < 0.99
    metrics = evaluate_calibration_metrics([(cal, True), (cal, True), (0.2, False)])
    assert 0.0 <= metrics["ece"] <= 1.0


@pytest.mark.django_db
def test_multiline_tabular_answer_key_pdf_and_empty_parse_guard():
    admin, c_admin, csrf = _setup_user_client("ak_table_admin", [RoleName.SUPER_ADMIN])
    r_ex = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Tabular Key Exam",
            "exam_date": "2026-12-04",
            "total_questions": 4,
            "available_sets": ["A"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_ex.status_code == 201
    ex_data = r_ex.json()["data"]
    set_id = ex_data["sets"][0]["id"]

    # Two-line table PDF ("Q01\nB\nQ02\nC\n...") mimicking PyMuPDF table extraction
    table_key_pdf = make_text_pdf(
        ["OFFICIAL ANSWER KEY — SET A", "Q01", "B", "Q02", "C", "Q03", "D", "Q04", "A, C"]
    )
    r_up = c_admin.post(
        f"/api/v1/admin/exams/{ex_data['id']}/answer-keys",
        {"exam_set_id": set_id, "file": SimpleUploadedFile("table_key.pdf", table_key_pdf, content_type="application/pdf")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_up.status_code == 201
    kv_id = r_up.json()["data"]["id"]

    r_parse = c_admin.post(f"/api/v1/admin/answer-keys/{kv_id}/parse", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_parse.status_code == 202

    preview = c_admin.get(f"/api/v1/admin/answer-keys/{kv_id}/preview").json()["data"]
    assert preview["status"] == "PARSED"
    assert len(preview["questions"]) == 4
    by_q = {q["question_number"]: q["accepted_answer_sets"] for q in preview["questions"]}
    assert by_q == {1: [["B"]], 2: [["C"]], 3: [["D"]], 4: [["A", "C"]]}
    assert all(q["is_verified"] is False for q in preview["questions"])

    # Verify All endpoint marks all questions verified in one request and blocks after publish
    r_vall = c_admin.post(f"/api/v1/admin/answer-keys/{kv_id}/verify-all", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_vall.status_code == 200
    assert all(q["is_verified"] is True for q in r_vall.json()["data"]["questions"])

    r_pub = c_admin.post(f"/api/v1/admin/answer-keys/{kv_id}/publish", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_pub.status_code == 200

    r_vall_pub = c_admin.post(f"/api/v1/admin/answer-keys/{kv_id}/verify-all", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_vall_pub.status_code == 409

    # Empty/unparseable PDF must fail cleanly rather than marking empty version as PARSED
    bad_pdf = make_text_pdf(["No answers included on this page"])
    r_bad_up = c_admin.post(
        f"/api/v1/admin/exams/{ex_data['id']}/answer-keys",
        {"exam_set_id": set_id, "file": SimpleUploadedFile("empty_key.pdf", bad_pdf, content_type="application/pdf")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    kv_bad_id = r_bad_up.json()["data"]["id"]
    c_admin.post(f"/api/v1/admin/answer-keys/{kv_bad_id}/parse", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    bad_preview = c_admin.get(f"/api/v1/admin/answer-keys/{kv_bad_id}/preview").json()["data"]
    assert bad_preview["status"] == "DRAFT"
    assert bad_preview["questions"] == []
    r_vall_empty = c_admin.post(f"/api/v1/admin/answer-keys/{kv_bad_id}/verify-all", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_vall_empty.status_code == 400


@pytest.mark.django_db
def test_multiple_and_merged_answer_key_pdfs_upload_and_parse():
    import pymupdf

    admin, c_admin, csrf = _setup_user_client("ak_batch_admin", [RoleName.SUPER_ADMIN])
    r_ex = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Multi-Set Merged Key Exam",
            "exam_date": "2026-12-09",
            "total_questions": 4,
            "available_sets": ["A", "B", "C", "D"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_ex.status_code == 201
    ex_data = r_ex.json()["data"]
    exam_id = ex_data["id"]
    sets_by_code = {s["set_code"]: s["id"] for s in ex_data["sets"]}

    # Build a merged 2-page multi-set key PDF (Page 1 = Set A two-line table, Page 2 = Set B inline list)
    p_a = make_text_pdf(["OFFICIAL ANSWER KEY - SET A", "Q01", "B", "Q02", "C", "Q03", "D", "Q04", "A"])
    p_b = make_text_pdf(["OFFICIAL ANSWER KEY - SET B", "1 - D", "2 - A", "3 - B", "4 - C"])
    doc_merged = pymupdf.open()
    for raw in (p_a, p_b):
        src = pymupdf.open(stream=raw, filetype="pdf")
        doc_merged.insert_pdf(src)
        src.close()
    merged_ab_bytes = doc_merged.tobytes(deflate=True)
    doc_merged.close()

    # Build a 2-page single-set key for Set C (must stay together as one Set C key across pages)
    p_c1 = make_text_pdf(["OFFICIAL ANSWER KEY — SET C", "1 - C", "2 - D"])
    p_c2 = make_text_pdf(["3 - A", "4 - B"])
    doc_c = pymupdf.open()
    for raw in (p_c1, p_c2):
        src = pymupdf.open(stream=raw, filetype="pdf")
        doc_c.insert_pdf(src)
        src.close()
    set_c_bytes = doc_c.tobytes(deflate=True)
    doc_c.close()

    r_batch = c_admin.post(
        f"/api/v1/admin/exams/{exam_id}/answer-keys/batch",
        {
            "exam_set_id": sets_by_code["A"],
            "auto_detect_set": "true",
            "auto_split_merged": "true",
            "auto_parse": "true",
            "files": [
                SimpleUploadedFile("merged_ab.pdf", merged_ab_bytes, content_type="application/pdf"),
                SimpleUploadedFile("set_c_multipage.pdf", set_c_bytes, content_type="application/pdf"),
            ],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_batch.status_code == 201
    b_data = r_batch.json()["data"]
    assert b_data["created_count"] == 3
    assert b_data["parsed_count"] == 3
    assert b_data["errors"] == []

    by_set = {v["set_code"]: {q["question_number"]: q["accepted_answer_sets"] for q in v["questions"]} for v in b_data["versions"]}
    assert by_set["A"] == {1: [["B"]], 2: [["C"]], 3: [["D"]], 4: [["A"]]}
    assert by_set["B"] == {1: [["D"]], 2: [["A"]], 3: [["B"]], 4: [["C"]]}
    assert by_set["C"] == {1: [["C"]], 2: [["D"]], 3: [["A"]], 4: [["B"]]}

    # Scanned/OMR bubble answer key uploaded via batch with explicit Set A
    omr_key = make_omr_bubble_pdf({1: ["A"], 2: ["B"], 3: ["C"], 4: ["D"]}, total_questions=4)
    r_omr = c_admin.post(
        f"/api/v1/admin/exams/{exam_id}/answer-keys/batch",
        {
            "exam_set_id": sets_by_code["A"],
            "auto_detect_set": "false",
            "auto_split_merged": "false",
            "files": [SimpleUploadedFile("omr_key.pdf", omr_key, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_omr.status_code == 201
    omr_v = r_omr.json()["data"]["versions"][0]
    assert omr_v["status"] == "PARSED"
    assert {q["question_number"]: q["accepted_answer_sets"] for q in omr_v["questions"]} == {
        1: [["A"]],
        2: [["B"]],
        3: [["C"]],
        4: [["D"]],
    }

    # Mixed batch: valid Set D + malicious PDF records error & SecurityAlert without losing Set D
    key_d = make_text_pdf(["SET D", "1 - A", "2 - B", "3 - C", "4 - D"])
    mal_key = make_text_pdf(["1 - A"]) + b"\n/JavaScript (evil())\n"
    r_mix = c_admin.post(
        f"/api/v1/admin/exams/{exam_id}/answer-keys/batch",
        {
            "exam_set_id": sets_by_code["D"],
            "files": [
                SimpleUploadedFile("mal_key.pdf", mal_key, content_type="application/pdf"),
                SimpleUploadedFile("set_d.pdf", key_d, content_type="application/pdf"),
            ],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_mix.status_code == 201
    mix_d = r_mix.json()["data"]
    assert mix_d["parsed_count"] == 1
    assert mix_d["versions"][0]["set_code"] == "D"
    assert len(mix_d["errors"]) == 1
    assert mix_d["errors"][0]["error_code"] == "SECURITY_SCAN_REJECTED"


@pytest.mark.django_db
def test_admin_delete_exam_cleans_up_dependents_and_protects_finalized():
    from apps.common.storage import storage_service
    from apps.documents.models import UploadedDocument
    from apps.evaluations.models import AuditLog, GradingRun
    from apps.students.models import BatchUpload, StudentSubmission

    admin, c_admin, csrf_admin = _setup_user_client("ex_del_admin", [RoleName.SUPER_ADMIN], ip="198.51.100.71")
    reviewer, c_rev, csrf_rev = _setup_user_client("ex_del_rev", [RoleName.REVIEWER], ip="198.51.100.72")

    # 1. Exam with answer keys + student submission + grading run (non-finalized) deletes cleanly via PROTECT cleanup
    r_ex1 = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Temp Exam To Delete",
            "exam_date": "2026-12-12",
            "total_questions": 2,
            "available_sets": ["A"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_ex1.status_code == 201
    ex1 = r_ex1.json()["data"]
    ex1_id = ex1["id"]
    set1_id = ex1["sets"][0]["id"]

    key_pdf = make_text_pdf(["SET A", "1 - A", "2 - B"])
    r_ak = c_admin.post(
        f"/api/v1/admin/exams/{ex1_id}/answer-keys/batch",
        {
            "exam_set_id": set1_id,
            "files": [SimpleUploadedFile("temp_key.pdf", key_pdf, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_ak.status_code == 201

    # Pause in MANUAL_REVIEW (multi-marked sheet with multiple_marks_as_wrong=false) so it is NOT finalized yet
    ambig_sheet_pdf = make_omr_bubble_pdf({1: ["A", "B"], 2: ["B"]}, total_questions=2)
    r_sub = c_admin.post(
        "/api/v1/submissions",
        {
            "exam_id": ex1_id,
            "exam_set_id": set1_id,
            "full_name": "Delete Test Student",
            "roll_number": "DEL-001",
            "identity_confirmed": "true",
            "multiple_marks_as_wrong": "false",
            "file": SimpleUploadedFile("del_sheet.pdf", ambig_sheet_pdf, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_sub.status_code == 202
    assert r_sub.json()["data"]["submission_status"] != "FINALIZED"

    sub_doc_keys = list(UploadedDocument.objects.filter(exam_id=ex1_id).values_list("storage_key", flat=True))
    assert sub_doc_keys

    r_del = c_rev.delete(f"/api/v1/admin/exams/{ex1_id}", HTTP_X_CSRFTOKEN=csrf_rev)
    assert r_del.status_code == 200
    assert r_del.json()["data"]["deleted"] is True
    assert not Exam.objects.filter(id=ex1_id).exists()
    assert not ExamSet.objects.filter(exam_id=ex1_id).exists()
    assert not StudentSubmission.objects.filter(exam_id=ex1_id).exists()
    assert not BatchUpload.objects.filter(exam_id=ex1_id).exists()
    assert not GradingRun.objects.filter(exam_id=ex1_id).exists()
    assert not UploadedDocument.objects.filter(exam_id=ex1_id).exists()
    for sk in sub_doc_keys:
        assert not storage_service.exists(sk)
    assert AuditLog.objects.filter(action="EXAM_DELETED", resource_id=ex1_id).exists()

    # Deleting non-existent exam returns 404
    r_404 = c_admin.delete(f"/api/v1/admin/exams/{ex1_id}", HTTP_X_CSRFTOKEN=csrf_admin)
    assert r_404.status_code == 404

    # 2. Exam with FINALIZED GradingRun rejects Reviewer (403) and allows Super Admin (200)
    r_ex2 = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Finalized Exam Delete Test",
            "exam_date": "2026-12-12",
            "total_questions": 2,
            "available_sets": ["A"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    ex2_id = r_ex2.json()["data"]["id"]
    set2_id = r_ex2.json()["data"]["sets"][0]["id"]
    r_ak2 = c_admin.post(
        f"/api/v1/admin/exams/{ex2_id}/answer-keys/batch",
        {
            "exam_set_id": set2_id,
            "files": [SimpleUploadedFile("temp_key2.pdf", key_pdf, content_type="application/pdf")],
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    kv2_id = r_ak2.json()["data"]["versions"][0]["id"]
    c_admin.post(f"/api/v1/admin/answer-keys/{kv2_id}/publish", {"confirm_all_verified": True}, format="json", HTTP_X_CSRFTOKEN=csrf_admin)

    sheet_pdf = make_omr_bubble_pdf({1: ["A"], 2: ["B"]}, total_questions=2)
    r_sub2 = c_admin.post(
        "/api/v1/submissions",
        {
            "exam_id": ex2_id,
            "exam_set_id": set2_id,
            "full_name": "Finalized Student",
            "roll_number": "DEL-FIN-002",
            "identity_confirmed": "true",
            "file": SimpleUploadedFile("del_fin.pdf", sheet_pdf, content_type="application/pdf"),
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf_admin,
    )
    assert r_sub2.status_code == 202
    sub2 = StudentSubmission.objects.get(id=r_sub2.json()["data"]["id"])
    if not GradingRun.objects.filter(exam_id=ex2_id, status="FINALIZED").exists():
        run2 = evaluate_document(document=sub2.uploaded_document, actor_user=admin)
        finalize_grading_run(run2, admin)

    r_rev_blocked = c_rev.delete(f"/api/v1/admin/exams/{ex2_id}", HTTP_X_CSRFTOKEN=csrf_rev)
    assert r_rev_blocked.status_code == 403
    assert r_rev_blocked.json()["error"]["code"] == "FINALIZED_EXAM_PROTECTED"
    assert Exam.objects.filter(id=ex2_id).exists()

    fin_keys = list(UploadedDocument.objects.filter(exam_id=ex2_id).values_list("storage_key", flat=True))
    r_admin_del = c_admin.delete(f"/api/v1/admin/exams/{ex2_id}", HTTP_X_CSRFTOKEN=csrf_admin)
    assert r_admin_del.status_code == 200
    assert not Exam.objects.filter(id=ex2_id).exists()
    for sk in fin_keys:
        assert not storage_service.exists(sk)
