from django.urls import path

from . import views

app_name = "apontamentos"

urlpatterns = [
    path("", views.mapa, name="mapa"),
    path("lista/", views.lista, name="lista"),
    path("municipio/<int:cod_ibge>/", views.municipio, name="municipio"),
]
