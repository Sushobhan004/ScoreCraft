from django.urls import path
from .views import (
    EvaluationDetailView,
    EvaluationFinalizeView,
    EvaluationItemsView,
    EvaluationReportPdfView,
    EvaluationReportXlsxView,
    EvaluationsListCreateView,
)

urlpatterns = [
    path("evaluations", EvaluationsListCreateView.as_view()),
    path("evaluations/<uuid:eval_id>", EvaluationDetailView.as_view()),
    path("evaluations/<uuid:eval_id>/items", EvaluationItemsView.as_view()),
    path("evaluations/<uuid:eval_id>/finalize", EvaluationFinalizeView.as_view()),
    path("evaluations/<uuid:eval_id>/report.pdf", EvaluationReportPdfView.as_view()),
    path("evaluations/<uuid:eval_id>/report.xlsx", EvaluationReportXlsxView.as_view()),
]
