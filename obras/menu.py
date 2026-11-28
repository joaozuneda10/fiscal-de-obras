from django.urls import reverse


def build(request):
    return [
        {"group": "Obras federais no PR", "items": [
            {"label": "Mapa", "url": reverse("obras:mapa"), "icon": "map-pin"},
            {"label": "Lista de obras", "url": reverse("obras:lista"), "icon": "file-text"},
        ]},
        {"group": "Transparência", "items": [
            {"label": "Sobre os dados", "url": reverse("obras:sobre"), "icon": "info"},
        ]},
    ]
