from django.conf import settings


def projeto(request):
    return {"fiscal": settings.FISCAL}
