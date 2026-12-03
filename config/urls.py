from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("apontamentos/", include("apontamentos.urls")),
    path("itaipu/", include("itaipu.urls")),
    path("", include("obras.urls")),
]
