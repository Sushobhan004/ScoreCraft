from decimal import Decimal
import json
import cv2
import numpy as np
import pymupdf
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, DeviceStatus, RoleName, User, UserRole
from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
from apps.common.storage import storage_service
from apps.documents.models import DetectionStatus, DocumentStatus, RecognizedAnswer, ReviewStatus, UploadedDocument
from apps.evaluations.models import AuditLog
from apps.evaluations.scoring import evaluate_document, finalize_grading_run
from apps.exams.models import AnswerKeyQuestion, AnswerKeyStatus, AnswerKeyVersion, Exam, ExamSet, MarkingScheme
from apps.ocr.benchmark import run_benchmark
from apps.ocr.classifier import calibrate_confidence, evaluate_calibration_metrics
from apps.ocr.dataset_generator import CATEGORIES, generate_synthetic_dataset
from apps.ocr.preprocessing import preprocess_page_image
from apps.ocr.processor import process_pdf_pages
from apps.ocr.validator import PdfValidationError, validate_and_scan_pdf, validate_and_scan_pdf_file
from tests.helpers import VirtualWebAuthnDevice, authenticate_client_with_csrf, make_omr_bubble_pdf


def _create_authenticated_client(username: str, roles: list[str], ip: str = "198.51.100.77"):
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


def _make_multilayout_sheet(
    selections: dict[int, list[str]],
    *,
    mark_kinds: dict[int, str] | None = None,
    columns: int = 1,
    options: tuple[str, ...] = ("A", "B", "C", "D"),
    total_questions: int = 4,
    rotation: int | None = None,
    skew_deg: float = 0.0,
) -> bytes:
    from apps.ocr.dataset_generator import QuestionIntent, _images_to_pdf_bytes, _render_omr_page_images

    kinds = mark_kinds or {}
    intents = []
    for q in range(1, total_questions + 1):
        opts = selections.get(q, [])
        mk = kinds.get(q, "BLANK" if not opts else ("MULTIPLE" if len(opts) > 1 else "SOLID"))
        status = "BLANK" if mk == "BLANK" else ("MULTIPLE_MARKS" if len(opts) > 1 else ("UNCERTAIN" if mk in ("FAINT", "PARTIAL", "CROSSED_OUT") else opts[0]))
        intents.append(QuestionIntent(q, mk, opts, status))

    tmpl = "TWO_COL_OMR_4" if columns == 2 else ("FIVE_OPT_OMR" if len(options) == 5 else "SINGLE_COL_OMR_4")
    imgs = _render_omr_page_images(
        intents,
        template_name=tmpl,
        width=1000,
        height=1200,
        student_id="TST-001",
    )
    img = imgs[0]
    if abs(skew_deg) > 0.1:
        h, w = img.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), skew_deg, 0.96)
        img = cv2.warpAffine(img, m, (w, h), borderValue=(255, 255, 255))
    if rotation is not None:
        img = cv2.rotate(img, rotation)
    return _images_to_pdf_bytes([img])


@pytest.mark.parametrize(
    "rot_code",
    [None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE],
)
def test_orientation_normalization_all_four_rotations(rot_code):
    expected = {1: ["A"], 2: ["C"], 3: ["B"], 4: ["D"]}
    pdf_bytes = _make_multilayout_sheet(expected, rotation=rot_code)
    _, items, _ = process_pdf_pages(
        pdf_bytes=pdf_bytes,
        document_type="PRINTED_SHEET",
        total_questions=4,
        template_name="SINGLE_COL_OMR_4",
    )
    assert len(items) == 4
    for q_num, opts in expected.items():
        it = items[q_num - 1]
        assert it.extracted_options == opts
        assert it.detection_status == opts[0]
        assert it.review_required is False


def test_cv_classifier_handles_faint_partial_crossed_out_tick_blank_multi_and_two_col():
    # Two-column 8-question sheet + 5-option + ambiguous marks
    pdf_2col = _make_multilayout_sheet(
        {1: ["A"], 2: ["D"], 3: ["B"], 4: [], 5: ["C"], 6: ["A", "C"], 7: ["B"], 8: ["D"]},
        columns=2,
        total_questions=8,
    )
    _, items_2col, _ = process_pdf_pages(
        pdf_bytes=pdf_2col,
        document_type="PRINTED_SHEET",
        total_questions=8,
        template_name="TWO_COL_OMR_4",
    )
    by_q = {it.question_number: it for it in items_2col}
    assert by_q[1].detection_status == "A"
    assert by_q[4].detection_status == "BLANK"
    assert by_q[6].detection_status == "MULTIPLE_MARKS"
    assert by_q[6].extracted_options == ["A", "C"]
    assert by_q[8].detection_status == "D"

    # Five-option OMR sheet with E
    pdf_5 = _make_multilayout_sheet(
        {1: ["E"], 2: ["B"], 3: ["A"], 4: ["D"]},
        options=("A", "B", "C", "D", "E"),
        total_questions=4,
    )
    _, items_5, _ = process_pdf_pages(
        pdf_bytes=pdf_5,
        document_type="PRINTED_SHEET",
        total_questions=4,
        template_name="FIVE_OPT_OMR",
    )
    assert [it.detection_status for it in items_5] == ["E", "B", "A", "D"]

    # Faint, partial fill, crossed-out, tick, skew
    pdf_ambig = _make_multilayout_sheet(
        {1: ["A"], 2: ["B"], 3: ["C"], 4: ["D"], 5: ["A"]},
        mark_kinds={1: "FAINT", 2: "PARTIAL", 3: "CROSSED_OUT", 4: "TICK", 5: "SOLID"},
        total_questions=5,
        skew_deg=-4.2,
    )
    _, items_ambig, _ = process_pdf_pages(
        pdf_bytes=pdf_ambig,
        document_type="PRINTED_SHEET",
        total_questions=5,
        template_name="SINGLE_COL_OMR_4",
    )
    am_q = {it.question_number: it for it in items_ambig}
    assert am_q[1].detection_status == "UNCERTAIN" and "FAINT_MARK" in am_q[1].anomaly_flags
    assert am_q[2].detection_status == "UNCERTAIN" and "PARTIAL_FILL" in am_q[2].anomaly_flags
    assert am_q[3].detection_status == "UNCERTAIN" and "CROSSED_OUT" in am_q[3].anomaly_flags
    assert am_q[4].detection_status == "D" and "TICK_MARK" in am_q[4].anomaly_flags
    assert am_q[5].detection_status == "A" and am_q[5].confidence_tier == "HIGH"


def test_confidence_calibration_and_missing_question_invalid_region():
    pdf_clean = make_omr_bubble_pdf({1: ["A"], 2: ["B"], 3: ["C"]}, total_questions=3)
    # Ask for 5 questions when physical sheet only has 3 -> Q4 and Q5 must be INVALID_REGION
    _, items, _ = process_pdf_pages(
        pdf_bytes=pdf_clean,
        document_type="PRINTED_SHEET",
        total_questions=5,
        template_name="SINGLE_COL_OMR_4",
    )
    by_q = {it.question_number: it for it in items}
    assert by_q[1].detection_status == "A"
    assert by_q[4].detection_status == "INVALID_REGION"
    assert by_q[5].review_status == "INVALID_QUESTION"

    # Calibration monotonicity & ECE sanity
    c_low = calibrate_confidence(0.35, "OMR_BUBBLE", is_low_contrast=True)
    c_high = calibrate_confidence(0.95, "OMR_BUBBLE", is_low_contrast=False)
    assert c_low < 0.5 < c_high
    ece = evaluate_calibration_metrics([(0.95, True), (0.95, True), (0.20, False), (0.85, True)])
    assert ece["ece"] < 0.25


def test_streaming_validator_file_checks(tmp_path):
    valid_pdf = make_omr_bubble_pdf({1: ["A"]}, total_questions=1)
    p = tmp_path / "good.pdf"
    p.write_bytes(valid_pdf)
    res = validate_and_scan_pdf_file("good.pdf", p)
    assert res.page_count == 1
    assert res.file_size == len(valid_pdf)

    bad = tmp_path / "split_js.pdf"
    bad.write_bytes(valid_pdf + b"/JavaScript (evil())")
    with pytest.raises(PdfValidationError) as exc:
        validate_and_scan_pdf_file("split_js.pdf", bad)
    assert exc.value.is_security_threat is True


@pytest.mark.django_db
def test_api_bugfixes_crop_validation_cross_exam_and_audit_trail():
    admin, c_admin, csrf = _create_authenticated_client("audit_admin", [RoleName.SUPER_ADMIN])

    # Templates endpoint works
    r_tmpl = c_admin.get("/api/v1/documents/templates")
    assert r_tmpl.status_code == 200
    assert any(t["name"] == "TWO_COL_OMR_4" for t in r_tmpl.json()["data"])

    # Create Exam 1 and Exam 2
    def _mk_exam(name: str):
        resp = c_admin.post(
            "/api/v1/admin/exams",
            {
                "name": name,
                "exam_date": "2026-12-01",
                "total_questions": 2,
                "available_sets": ["A"],
                "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
            },
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert resp.status_code == 201
        d = resp.json()["data"]
        return d["id"], d["sets"][0]["id"], d["active_marking_scheme"]["id"]

    ex1_id, s1_id, sch1_id = _mk_exam("Exam Alpha")
    ex2_id, s2_id, sch2_id = _mk_exam("Exam Beta")

    # Publish answer key on Exam 1 Set A
    r_ak1 = c_admin.post(
        f"/api/v1/admin/exams/{ex1_id}/answer-keys",
        {"exam_set_id": s1_id, "questions": [{"question_number": 1, "accepted_answers": ["A"]}, {"question_number": 2, "accepted_answers": ["B"]}]},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_ak1.status_code == 201
    kv1_id = r_ak1.json()["data"]["id"]
    c_admin.patch(f"/api/v1/admin/answer-keys/{kv1_id}/questions/1", {"accepted_answers": ["A"], "is_verified": True}, format="json", HTTP_X_CSRFTOKEN=csrf)
    c_admin.patch(f"/api/v1/admin/answer-keys/{kv1_id}/questions/2", {"accepted_answers": ["B"], "is_verified": True}, format="json", HTTP_X_CSRFTOKEN=csrf)
    c_admin.post(f"/api/v1/admin/answer-keys/{kv1_id}/publish", {}, format="json", HTTP_X_CSRFTOKEN=csrf)

    # Oversized upload rejected cleanly without persisting file in storage
    big_bytes = b"%PDF-1.4\n" + b"0" * 512
    with override_settings(MAX_UPLOAD_SIZE_BYTES=100):
        f_over = SimpleUploadedFile("over.pdf", big_bytes, content_type="application/pdf")
        r_over = c_admin.post(
            "/api/v1/documents",
            {"file": f_over, "exam_id": ex1_id, "exam_set_id": s1_id},
            format="multipart",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert r_over.status_code == 400
        assert r_over.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert UploadedDocument.objects.filter(original_filename="over.pdf").count() == 0

    # Upload & process valid document for Exam 1 Set A
    omr_pdf = make_omr_bubble_pdf({1: ["A"], 2: ["C"]}, total_questions=2)
    r_up = c_admin.post(
        "/api/v1/documents",
        {
            "file": SimpleUploadedFile("student_alpha.pdf", omr_pdf, content_type="application/pdf"),
            "exam_id": ex1_id,
            "exam_set_id": s1_id,
            "template_name": "SINGLE_COL_OMR_4",
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_up.status_code == 201
    doc_id = r_up.json()["data"]["id"]
    assert r_up.json()["data"]["template_name"] == "SINGLE_COL_OMR_4"

    r_proc = c_admin.post(f"/api/v1/documents/{doc_id}/process", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_proc.status_code == 202

    # Crop query validation returns 400 on bad params instead of 500
    r_bad_crop = c_admin.get(f"/api/v1/documents/{doc_id}/pages/1/crop?question_number=abc")
    assert r_bad_crop.status_code == 400
    assert r_bad_crop.json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid crop returns PNG image
    r_good_crop = c_admin.get(f"/api/v1/documents/{doc_id}/pages/1/crop?question_number=1")
    assert r_good_crop.status_code == 200
    assert r_good_crop["Content-Type"] == "image/png"

    # Reject invalid option choice Z on manual correction
    r_bad_opt = c_admin.patch(
        f"/api/v1/documents/{doc_id}/answers/2",
        {"corrected_options": ["Z"], "correction_reason": "test invalid option"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_bad_opt.status_code == 400
    assert r_bad_opt.json()["error"]["code"] == "VALIDATION_ERROR"

    # Reject cross-exam marking scheme mismatch
    r_cross = c_admin.post(
        "/api/v1/evaluations",
        {"document_id": doc_id, "answer_key_version_id": kv1_id, "marking_scheme_id": sch2_id},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_cross.status_code == 400
    assert r_cross.json()["error"]["code"] == "MARKING_SCHEME_EXAM_MISMATCH"

    # Evaluate and finalize properly (+4 -1 = 3.000)
    r_eval = c_admin.post("/api/v1/evaluations", {"document_id": doc_id}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_eval.status_code == 201
    ev_id = r_eval.json()["data"]["id"]
    assert Decimal(r_eval.json()["data"]["total_marks"]) == Decimal("3.000")

    r_fin = c_admin.post(f"/api/v1/evaluations/{ev_id}/finalize", {}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_fin.status_code == 200

    # Re-authenticate for finalized correction
    # Patch Q2 from C -> B and verify audit log captures original detection, corrected answer, prev & updated scores
    from django.utils import timezone
    sess = admin.auth_sessions.filter(revoked_at__isnull=True).first()
    assert sess is not None
    sess.last_reauthenticated_at = timezone.now()
    sess.save(update_fields=["last_reauthenticated_at"])

    r_corr = c_admin.patch(
        f"/api/v1/documents/{doc_id}/answers/2",
        {"corrected_options": ["B"], "correction_reason": "Misread faded mark"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_corr.status_code == 200
    assert r_corr.json()["data"]["detection_status"] == "B"
    assert r_corr.json()["data"]["review_required"] is False

    rev_log = AuditLog.objects.filter(action="FINALIZED_EVALUATION_REVISED", resource_id=ev_id).latest("created_at")
    assert rev_log.before_state["previous_total_marks"] == "3.000"
    assert rev_log.after_state["new_total_marks"] == "8.000"

    ans_log = AuditLog.objects.filter(action="ANSWER_MANUALLY_REVIEWED").latest("created_at")
    assert ans_log.before_state["previous_score"] == "3.000"
    assert ans_log.after_state["updated_score"] == "8.000"
    assert ans_log.before_state["detection_status"] == "C"
    assert ans_log.after_state["detection_status"] == "B"


def test_synthetic_120_sheet_dataset_generator_and_accuracy_benchmark(tmp_path):
    ds_dir = tmp_path / "synthetic_120"
    manifest_path = generate_synthetic_dataset(ds_dir, count=120, seed=2026)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["total_sheets"] == 120
    assert set(manifest["categories"]) == set(CATEGORIES)

    # Verify independent ground truth exists for every generated sheet
    for sheet in manifest["sheets"]:
        assert sheet["student_id"].startswith("SYN-2026-")
        assert (ds_dir / sheet["relative_path"]).exists()
        assert len(sheet["expected_detection_statuses"]) == sheet["total_questions"]

    results = run_benchmark(ds_dir, regenerate=False, count=120)
    assert results["total_sheets_in_manifest"] == 120
    assert results["corrupt_pdfs_rejected"] == results["corrupt_pdfs_tested"] == 3
    assert results["question_classification_accuracy"] >= 0.98
    assert results["blank_detection_accuracy"] >= 0.95
    assert results["multiple_mark_detection_accuracy"] >= 0.95
    assert results["score_calculation_accuracy_on_clean_sheets"] == 1.0
    assert results["uncertainty_flagged_for_review_rate"] == 1.0


@pytest.mark.django_db
def test_image_upload_validation_and_rejection():
    _, c_admin, csrf = _create_authenticated_client("img_admin", [RoleName.SUPER_ADMIN])

    # Spoofed .jpg signature rejected
    r_fake_jpg = c_admin.post(
        "/api/v1/documents",
        {"file": SimpleUploadedFile("fake.jpg", b"NOT_A_REAL_JPEG_BYTES", content_type="image/jpeg")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_fake_jpg.status_code == 400
    assert r_fake_jpg.json()["error"]["code"] == "INVALID_FILE_SIGNATURE"

    # Unsupported extension rejected
    r_bad_ext = c_admin.post(
        "/api/v1/documents",
        {"file": SimpleUploadedFile("notes.txt", b"1 - A\n2 - B\n", content_type="text/plain")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_bad_ext.status_code == 400
    assert r_bad_ext.json()["error"]["code"] == "INVALID_FILE_EXTENSION"

    # Valid PNG upload converted cleanly to 1-page canonical PDF
    img = np.full((400, 300, 3), 255, dtype=np.uint8)
    cv2.putText(img, "1 - A", (40, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    ok, png_buf = cv2.imencode(".png", img)
    assert ok
    r_ok_png = c_admin.post(
        "/api/v1/documents",
        {"file": SimpleUploadedFile("sheet.png", png_buf.tobytes(), content_type="image/png")},
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_ok_png.status_code == 201
    assert r_ok_png.json()["data"]["page_count"] == 1


@pytest.mark.django_db
def test_tamaulipas_end_to_end_real_test_and_damaged_sheets():
    from pathlib import Path
    from apps.ocr.validator import convert_validated_image_file_to_pdf

    repo_root = Path(__file__).resolve().parents[2]
    manifest_p = repo_root / "datasets" / "processed" / "split_manifest.json"
    if not manifest_p.exists():
        pytest.skip("Tamaulipas extracted dataset not present locally.")

    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    ds_root = Path(manifest["dataset_root"])
    test_recs = manifest["splits"]["test"]
    r90 = next((r for r in test_recs if r["jpg_rel"].endswith("School033/Grade12/File0058.jpg")), None)
    r100 = next((r for r in test_recs if r["jpg_rel"].endswith("School029/Grade11/File0055.jpg")), None)
    r_dmg = next((r for r in manifest["damaged_holdout"] if r["jpg_rel"].endswith("School029/Grade11/File0171.jpg")), None)
    if not (r90 and r100 and r_dmg and (ds_root / r90["jpg_rel"]).exists()):
        pytest.skip("Extracted Tamaulipas JPG files unavailable.")

    _, c_admin, csrf = _create_authenticated_client("tam_admin", [RoleName.SUPER_ADMIN])

    # Templates API advertises new trained Tamaulipas layouts
    tmpl_names = {t["name"] for t in c_admin.get("/api/v1/documents/templates").json()["data"]}
    assert {"TAM_3COL_90", "TAM_3COL_100", "AUTO"}.issubset(tmpl_names)

    # 1. End-to-end 90Q real Test JPG -> process -> crop -> evaluate -> finalize
    r_ex90 = c_admin.post(
        "/api/v1/admin/exams",
        {
            "name": "Tamaulipas 90Q Real Test",
            "exam_date": "2026-12-04",
            "total_questions": 90,
            "available_sets": ["A"],
            "marking_config": {"correct_marks": "4.000", "incorrect_marks": "-1.000", "unanswered_marks": "0.000"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_ex90.status_code == 201
    ex90 = r_ex90.json()["data"]
    key_qs_90 = [
        {"question_number": q, "accepted_answers": ["A"], "is_verified": True}
        for q in range(1, 91)
    ]
    kv90 = c_admin.post(
        f"/api/v1/admin/exams/{ex90['id']}/answer-keys",
        {"exam_set_id": ex90["sets"][0]["id"], "questions": key_qs_90},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    ).json()["data"]
    assert c_admin.post(f"/api/v1/admin/answer-keys/{kv90['id']}/publish", {}, format="json", HTTP_X_CSRFTOKEN=csrf).status_code == 200

    jpg90_bytes = (ds_root / r90["jpg_rel"]).read_bytes()
    r_up90 = c_admin.post(
        "/api/v1/documents",
        {
            "file": SimpleUploadedFile("tam90_test.jpg", jpg90_bytes, content_type="image/jpeg"),
            "exam_id": ex90["id"],
            "exam_set_id": ex90["sets"][0]["id"],
            "template_name": "TAM_3COL_90",
        },
        format="multipart",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r_up90.status_code == 201
    doc90_id = r_up90.json()["data"]["id"]
    assert c_admin.post(f"/api/v1/documents/{doc90_id}/process", {}, format="json", HTTP_X_CSRFTOKEN=csrf).status_code == 202

    doc90_pages = c_admin.get(f"/api/v1/documents/{doc90_id}/pages").json()["data"]
    doc90_answers = c_admin.get(f"/api/v1/documents/{doc90_id}/answers").json()["data"]
    assert len(doc90_answers) == 90
    assert doc90_pages[0]["width"] == 1200
    assert doc90_pages[0]["height"] == 1600
    assert c_admin.get(f"/api/v1/documents/{doc90_id}/pages/1/crop?question_number=1").status_code == 200

    tok_map = {"A": "A", "B": "B", "C": "C", "D": "D", "X": "BLANK", "M": "MULTIPLE_MARKS"}
    ans90_by_q = {a["question_number"]: a for a in doc90_answers}
    for q in range(1, 91):
        assert ans90_by_q[q]["detection_status"] == tok_map[r90["answers"][str(q)]]
    assert ans90_by_q[7]["is_blank"] is True

    # Safety gate refuses scoring while MULTIPLE_MARKS Q46 requires review
    r_blocked = c_admin.post("/api/v1/evaluations", {"document_id": doc90_id}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_blocked.status_code == 400
    assert r_blocked.json()["error"]["code"] == "UNRESOLVED_RECOGNITION_ERRORS"

    # Resolve all pending review items cleanly via review API
    for q_rev in [a["question_number"] for a in doc90_answers if a["review_required"]]:
        r_fix = c_admin.patch(
            f"/api/v1/documents/{doc90_id}/answers/{q_rev}",
            {
                "corrected_options": ans90_by_q[q_rev]["extracted_options"],
                "correction_reason": "Verified optical multi-mark during manual review",
            },
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert r_fix.status_code == 200

    # Deterministic score evaluation on reviewed 90Q sheet
    r_ev90 = c_admin.post("/api/v1/evaluations", {"document_id": doc90_id}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r_ev90.status_code == 201
    ev90 = r_ev90.json()["data"]
    exp_correct = sum(1 for q in range(1, 91) if r90["answers"][str(q)] == "A")
    exp_wrong = sum(1 for q in range(1, 91) if r90["answers"][str(q)] in ("B", "C", "D", "M"))
    assert ev90["correct_count"] == exp_correct
    assert ev90["incorrect_count"] == exp_wrong
    assert ev90["unanswered_count"] == sum(1 for q in range(1, 91) if r90["answers"][str(q)] == "X")
    assert Decimal(ev90["total_marks"]) == Decimal(exp_correct * 4 - exp_wrong)
    assert c_admin.post(f"/api/v1/evaluations/{ev90['id']}/finalize", {}, format="json", HTTP_X_CSRFTOKEN=csrf).status_code == 200

    # 2. Rotated 90deg clockwise 100Q untouched Test sheet routed via AUTO template
    img100 = cv2.imread(str(ds_root / r100["jpg_rel"]))
    img100_rot = cv2.rotate(img100, cv2.ROTATE_90_CLOCKWISE)
    ok_r, buf100 = cv2.imencode(".jpg", img100_rot)
    assert ok_r
    tmp_jpg = ds_root.parent / "processed" / "_tmp_rot100_test.jpg"
    tmp_jpg.write_bytes(buf100.tobytes())
    try:
        pdf100_bytes, _ = convert_validated_image_file_to_pdf("rot100.jpg", tmp_jpg)
    finally:
        tmp_jpg.unlink(missing_ok=True)
    _, items100, _ = process_pdf_pages(
        pdf_bytes=pdf100_bytes,
        document_type="PRINTED_SHEET",
        total_questions=100,
        template_name="AUTO",
    )
    assert len(items100) == 100
    by_q100 = {it.question_number: it for it in items100}
    for q in range(1, 101):
        assert by_q100[q].detection_status == tok_map[r100["answers"][str(q)]]
    assert by_q100[93].detection_status == "MULTIPLE_MARKS"
    assert by_q100[93].extracted_options == ["A", "D"]
    assert by_q100[93].review_required is True

    # 3. Damaged physical holdout sheet must flag torn region as INVALID_REGION (never guess)
    pdf_dmg, _ = convert_validated_image_file_to_pdf("dmg.jpg", ds_root / r_dmg["jpg_rel"])
    _, items_dmg, _ = process_pdf_pages(
        pdf_bytes=pdf_dmg,
        document_type="PRINTED_SHEET",
        total_questions=100,
        template_name="TAM_3COL_100",
    )
    dmg_inv = [it.question_number for it in items_dmg if it.detection_status == "INVALID_REGION"]
    assert [26, 27, 28, 29, 30, 31, 32, 33] == dmg_inv
    assert all(items_dmg[q - 1].review_required is True for q in dmg_inv)


def test_thin_outline_two_col_omr_with_header_circles():
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as rl_canvas

    buf = io.BytesIO()
    pw, ph = A4  # 595 x 842 pt -> renders at 1654 x 2339 px at 200 DPI
    c = rl_canvas.Canvas(buf, pagesize=A4)
    # Title / instruction line with circular glyph shapes near top
    c.setFont("Helvetica-Bold", 14)
    c.drawString(150, ph - 48, "OO  MCQ STUDENT ANSWER SHEET - SET A")

    choices = ["A", "B", "C", "D"]
    expected: dict[int, str] = {}
    left_xs = [113, 154, 195, 236]
    right_xs = [365, 406, 447, 488]
    c.setLineWidth(0.7)
    for row in range(20):
        cy = ph - (164 + row * 30)
        q_left = row + 1
        q_right = 21 + row
        ans_l = (row * 3 + 1) % 4
        ans_r = (row * 2 + 3) % 4
        expected[q_left] = choices[ans_l]
        expected[q_right] = choices[ans_r]
        c.setFont("Helvetica", 9)
        c.drawString(left_xs[0] - 28, cy - 3, f"{q_left}.")
        c.drawString(right_xs[0] - 28, cy - 3, f"{q_right}.")
        for k in range(4):
            c.circle(left_xs[k], cy, 8, stroke=1, fill=1 if k == ans_l else 0)
            c.circle(right_xs[k], cy, 8, stroke=1, fill=1 if k == ans_r else 0)
    c.save()

    _, items, _ = process_pdf_pages(
        pdf_bytes=buf.getvalue(),
        document_type="PRINTED_SHEET",
        total_questions=40,
        template_name="AUTO",
    )
    assert len(items) == 40
    for it in items:
        assert it.detection_status == expected[it.question_number]
        assert it.review_required is False
        assert it.bounding_box["w"] < 550


def test_pdf_validator_allows_benign_streams_and_fit_openaction_while_blocking_threats(tmp_path):
    doc = pymupdf.open()
    for p_i in range(3):
        page = doc.new_page()
        page.insert_text((50, 50), f"Merged page {p_i + 1}")
    # Inject raw image binary payload containing literal bytes (/JS, /AA, /JavaScript, /OpenAction)
    img_xref = doc.get_new_xref()
    doc.update_object(
        img_xref,
        "<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 /ColorSpace /DeviceGray /Length 28 >>",
    )
    doc.update_stream(img_xref, b"\x00\xff/JS /js /AA /JavaScript ", compress=False)
    # Add harmless /OpenAction page-fit array on Catalog + XObject named /AA (common in merged PDFs)
    cat_xref = doc.pdf_catalog()
    page_xref = doc[0].xref
    doc.xref_set_key(cat_xref, "OpenAction", f"[{page_xref} 0 R /Fit]")
    res_info = doc.xref_get_key(page_xref, "Resources")
    res_num = int(res_info[1].split()[0])
    doc.xref_set_key(res_num, "XObject", f"<< /AA {img_xref} 0 R >>")
    safe_bytes = doc.tobytes(deflate=False)
    doc.close()

    res_mem = validate_and_scan_pdf("merged_ok.pdf", safe_bytes)
    assert res_mem.page_count == 3
    safe_path = tmp_path / "merged_ok.pdf"
    safe_path.write_bytes(safe_bytes)
    res_disk = validate_and_scan_pdf_file("merged_ok.pdf", safe_path)
    assert res_disk.page_count == 3

    # Post-EOF /JavaScript and /JS threats still rejected
    for idx, suffix in enumerate([b"\n/JavaScript (app.alert(1))\n", b"\n/JS (evil())\n"]):
        p_bad = tmp_path / f"bad_eof_{idx}.pdf"
        p_bad.write_bytes(safe_bytes + suffix)
        with pytest.raises(PdfValidationError) as exc_eof:
            validate_and_scan_pdf_file(p_bad.name, p_bad)
        assert exc_eof.value.code == "SECURITY_SCAN_REJECTED"
        assert exc_eof.value.is_security_threat is True

    # Malicious /OpenAction dict must be rejected even inside compressed xref objects
    doc_oa = pymupdf.open(stream=safe_bytes, filetype="pdf")
    doc_oa.xref_set_key(doc_oa.pdf_catalog(), "OpenAction", "<< /S /Launch /F (cmd.exe) >>")
    mal_oa_bytes = doc_oa.tobytes(deflate=True)
    doc_oa.close()
    with pytest.raises(PdfValidationError) as exc_oa:
        validate_and_scan_pdf("mal_oa.pdf", mal_oa_bytes)
    assert exc_oa.value.code == "SECURITY_SCAN_REJECTED"
    assert exc_oa.value.is_security_threat is True

    # Malicious /AA on Catalog must be rejected
    doc_aa = pymupdf.open(stream=safe_bytes, filetype="pdf")
    doc_aa.xref_set_key(doc_aa.pdf_catalog(), "AA", "<< /WC << /S /JavaScript /JS (1) >> >>")
    mal_aa_bytes = doc_aa.tobytes(deflate=True)
    doc_aa.close()
    with pytest.raises(PdfValidationError) as exc_aa:
        validate_and_scan_pdf("mal_aa.pdf", mal_aa_bytes)
    assert exc_aa.value.code == "SECURITY_SCAN_REJECTED"
    assert exc_aa.value.is_security_threat is True

    # Harmless local /OpenAction GoTo dict and indirect /OpenAction GoTo ref must pass
    doc_goto = pymupdf.open(stream=safe_bytes, filetype="pdf")
    p_xref = doc_goto[0].xref
    doc_goto.xref_set_key(doc_goto.pdf_catalog(), "OpenAction", f"<< /Type /Action /S /GoTo /D [{p_xref} 0 R /Fit] >>")
    goto_inline_bytes = doc_goto.tobytes(deflate=True)
    doc_goto.close()
    assert validate_and_scan_pdf("goto_inline.pdf", goto_inline_bytes).page_count == 3

    doc_goto_ref = pymupdf.open(stream=safe_bytes, filetype="pdf")
    act_xref = doc_goto_ref.get_new_xref()
    p_xref2 = doc_goto_ref[0].xref
    doc_goto_ref.update_object(act_xref, f"<< /Type /Action /S /GoTo /D [{p_xref2} 0 R /XYZ 0 792 0] >>")
    doc_goto_ref.xref_set_key(doc_goto_ref.pdf_catalog(), "OpenAction", f"{act_xref} 0 R")
    goto_ref_bytes = doc_goto_ref.tobytes(deflate=True)
    doc_goto_ref.close()
    assert validate_and_scan_pdf("goto_ref.pdf", goto_ref_bytes).page_count == 3

    # Stream header with trailing spaces before newline ("stream \n") must still skip binary stream bytes
    stream_sp_bytes = goto_inline_bytes.replace(b"stream\n", b"stream \n", 1)
    assert validate_and_scan_pdf("stream_space.pdf", stream_sp_bytes).page_count == 3

    # Resource dictionaries naming /JS or /AA (e.g. inline Font/ExtGState or /Type0 font ref) must pass
    doc_res = pymupdf.open(stream=safe_bytes, filetype="pdf")
    font_xref = doc_res.get_new_xref()
    doc_res.update_object(font_xref, "<< /Type /Font /Subtype /Type0 /BaseFont /FakeFont >>")
    gs_xref = doc_res.get_new_xref()
    doc_res.update_object(gs_xref, "<< /CA 1.0 /ca 1.0 >>")
    p0_res_num = int(doc_res.xref_get_key(doc_res[0].xref, "Resources")[1].split()[0])
    doc_res.xref_set_key(p0_res_num, "Font", f"<< /JS {font_xref} 0 R >>")
    doc_res.xref_set_key(p0_res_num, "ExtGState", f"<< /AA {gs_xref} 0 R >>")
    res_bytes = doc_res.tobytes(deflate=True)
    doc_res.close()
    assert validate_and_scan_pdf("res_named.pdf", res_bytes).page_count == 3

    # Harmless Content Credentials / metadata JSON & C2PA binary embedded file passes while .js/.exe/script/unknown binary payloads reject
    doc_meta_emb = pymupdf.open(stream=safe_bytes, filetype="pdf")
    doc_meta_emb.embfile_add("Content Credentials Metadata", b'{"creator":"pdf-tool","pages":3}')
    meta_emb_bytes = doc_meta_emb.tobytes(deflate=True)
    doc_meta_emb.close()
    assert validate_and_scan_pdf("with_content_creds.pdf", meta_emb_bytes).page_count == 3

    doc_c2pa_bin = pymupdf.open(stream=safe_bytes, filetype="pdf")
    doc_c2pa_bin.embfile_add("Content Creation Manifest", b"\x00\x00\x00\x14jumb\x00\x00c2pa\x01\x02\xff")
    c2pa_bytes = doc_c2pa_bin.tobytes(deflate=True)
    doc_c2pa_bin.close()
    assert validate_and_scan_pdf("with_c2pa.pdf", c2pa_bytes).page_count == 3

    # C2PA Content Credentials JUMBF container with passive c2pa.icon <svg> badge must pass
    doc_c2pa_svg = pymupdf.open(stream=safe_bytes, filetype="pdf")
    c2pa_icon_jumbf = (
        b"\x00\x00\x01\x00jumb\x00\x00\x00\x1ejumdc2pa\x03c2pa.icon\x00image/svg+xml\x00"
        b'<svg width="64" height="64" viewBox="0 0 64 64"><path d="M0 0h64v64H0z"/></svg>'
    )
    doc_c2pa_svg.embfile_add("Content Credentials", c2pa_icon_jumbf)
    c2pa_svg_bytes = doc_c2pa_svg.tobytes(deflate=True)
    doc_c2pa_svg.close()
    assert validate_and_scan_pdf("with_c2pa_icon.pdf", c2pa_svg_bytes).page_count == 3

    for bad_name, bad_payload in [
        ("evil.js", b"app.alert(1)"),
        ("payload.exe", b"MZ\x90\x00\x03\x00\x00\x00"),
        ("Content Creation Script", b"<script>alert(1)</script>"),
        (
            "Content Credentials",
            b'\x00\x00\x01\x00jumb\x00\x00\x00\x1ejumdc2pa\x03c2pa.icon\x00<svg onload="alert(1)"></svg>',
        ),
        ("blob.dat", b"\x01\x02\x00\xff\xfe\x10\x20"),
    ]:
        doc_bad_emb = pymupdf.open(stream=safe_bytes, filetype="pdf")
        doc_bad_emb.embfile_add(bad_name, bad_payload)
        bad_emb_bytes = doc_bad_emb.tobytes(deflate=True)
        doc_bad_emb.close()
        with pytest.raises(PdfValidationError) as exc_emb:
            validate_and_scan_pdf("bad_emb.pdf", bad_emb_bytes)
        assert exc_emb.value.code == "SECURITY_SCAN_REJECTED"
        assert exc_emb.value.is_security_threat is True

    # Two-column space-separated key line ("Q01 A   Q21 B") parses both items cleanly
    twocol_key_pdf = pymupdf.open()
    pg = twocol_key_pdf.new_page()
    pg.insert_text((50, 80), "OFFICIAL ANSWER KEY - SET A\nQ01 A   Q21 B\nQ02 D   Q22 C")
    twocol_bytes = twocol_key_pdf.tobytes()
    twocol_key_pdf.close()
    _, key_items, _ = process_pdf_pages(pdf_bytes=twocol_bytes, document_type="ANSWER_KEY", total_questions=40)
    by_kq = {it.question_number: it.extracted_options for it in key_items}
    assert by_kq == {1: ["A"], 2: ["D"], 21: ["B"], 22: ["C"]}
