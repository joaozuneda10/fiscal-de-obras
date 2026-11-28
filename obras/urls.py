from django.urls import path

from . import views

app_name = "obras"

urlpatterns = [
    path("", views.mapa, name="mapa"),
    path("obras/", views.lista, name="lista"),
    path("obras/<str:id_projeto>/", views.detalhe, name="detalhe"),
    path("obras/<str:id_projeto>/resumo/", views.resumo, name="resumo"),
    path("sobre-os-dados/", views.sobre, name="sobre"),
]
