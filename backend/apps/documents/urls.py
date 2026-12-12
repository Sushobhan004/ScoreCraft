from django.urls import path
from .views import (
    DocumentAnswerCorrectView,
    DocumentAnswersView,
    DocumentDetailView,
    DocumentPageCropView,
    DocumentPageImageView,
    DocumentPagesView,
    DocumentProcessView,
    DocumentsListCreateView,
    DocumentTemplatesListView,
)

urlpatterns = [
    path("documents", DocumentsListCreateView.as_view()),
    path("documents/templates", DocumentTemplatesListView.as_view()),
    path("documents/<uuid:document_id>", DocumentDetailView.as_view()),
    path("documents/<uuid:document_id>/process", DocumentProcessView.as_view()),
    path("documents/<uuid:document_id>/pages", DocumentPagesView.as_view()),
    path("documents/<uuid:document_id>/pages/<int:page_num>/image", DocumentPageImageView.as_view()),
    path("documents/<uuid:document_id>/pages/<int:page_num>/crop", DocumentPageCropView.as_view()),
    path("documents/<uuid:document_id>/answers", DocumentAnswersView.as_view()),
    path("documents/<uuid:document_id>/answers/<int:q_num>", DocumentAnswerCorrectView.as_view()),
]
