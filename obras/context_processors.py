from django.conf import settings

from .menu import build


def projeto(request):
    return {"fiscal": settings.FISCAL, "menu": build(request)}
