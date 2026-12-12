from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.exams.urls")),
    path("api/v1/", include("apps.documents.urls")),
    path("api/v1/", include("apps.students.urls")),
    path("api/v1/", include("apps.evaluations.urls")),
]
