from django.urls import path

from . import views

app_name = "itaipu"

urlpatterns = [
    path("", views.painel, name="painel"),
    path("mapa/", views.mapa, name="mapa"),
    path("lista/", views.lista, name="lista"),
    path("municipio/<int:cod_ibge>/", views.municipio, name="municipio"),
    path("<str:conjunto>/<path:numero>/", views.detalhe, name="detalhe"),
]
