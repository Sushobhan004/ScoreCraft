from django.urls import path
from .views import (
    AdminBatchExcelExportView,
    AdminBatchStatusView,
    AdminExamExportExcelView,
    AdminExamExportPdfView,
    AdminExamStudentResultsView,
    AdminExportDetailView,
    AdminExportNotifyView,
    StudentDetailView,
    StudentsListCreateView,
    SubmissionBatchCreateView,
    SubmissionConfirmIdentityView,
    SubmissionStatusView,
    SubmissionsListCreateView,
)

urlpatterns = [
    path("students", StudentsListCreateView.as_view()),
    path("students/<uuid:student_id>", StudentDetailView.as_view()),
    path("submissions", SubmissionsListCreateView.as_view()),
    path("submissions/batch", SubmissionBatchCreateView.as_view()),
    path("submissions/<uuid:submission_id>/confirm-identity", SubmissionConfirmIdentityView.as_view()),
    path("submissions/<uuid:submission_id>/status", SubmissionStatusView.as_view()),
    path("admin/exams/<uuid:exam_id>/student-results", AdminExamStudentResultsView.as_view()),
    path("admin/exams/<uuid:exam_id>/export/excel", AdminExamExportExcelView.as_view()),
    path("admin/exams/<uuid:exam_id>/export/pdf", AdminExamExportPdfView.as_view()),
    path("admin/exports/<uuid:export_id>", AdminExportDetailView.as_view()),
    path("admin/exports/<uuid:export_id>/notify", AdminExportNotifyView.as_view()),
    path("admin/batches/<uuid:batch_id>/status", AdminBatchStatusView.as_view()),
    path("admin/batches/<uuid:batch_id>/export/excel", AdminBatchExcelExportView.as_view()),
]
