from django.conf import settings


def platform_context(request):
    return {
        "SYNTHETIC_DEMO_BANNER": settings.SAHAYAK_SETU.get("SYNTHETIC_DEMO_BANNER"),
        "SAHAYAK_CONFIG": settings.SAHAYAK_SETU,
    }
