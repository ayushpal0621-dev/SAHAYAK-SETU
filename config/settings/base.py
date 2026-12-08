import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-sahayak-setu-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() in ("true", "1", "yes")
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

USE_POSTGIS = os.environ.get("USE_POSTGIS", "True").lower() in ("true", "1", "yes")

# Auto-detect Homebrew GDAL/GEOS on macOS if present
if USE_POSTGIS:
    for env_key, candidates in [
        ("GDAL_LIBRARY_PATH", ["/opt/homebrew/opt/gdal/lib/libgdal.dylib", "/usr/local/opt/gdal/lib/libgdal.dylib"]),
        ("GEOS_LIBRARY_PATH", ["/opt/homebrew/opt/geos/lib/libgeos_c.dylib", "/usr/local/opt/geos/lib/libgeos_c.dylib"]),
    ]:
        if not os.environ.get(env_key):
            for path in candidates:
                if os.path.exists(path):
                    if env_key == "GDAL_LIBRARY_PATH":
                        GDAL_LIBRARY_PATH = path
                    else:
                        GEOS_LIBRARY_PATH = path
                    break

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    *(["django.contrib.gis"] if USE_POSTGIS else []),
    "rest_framework",
    "corsheaders",
    "channels",
    # Sahayak Setu domain apps
    "core",
    "accounts",
    "institutions",
    "hospitals",
    "blood_banks",
    "inventory",
    "emergency_requests",
    "matching",
    "reservations",
    "notifications",
    "ambulances",
    "tracking",
    "audit",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.RequestIDMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.platform_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DB_ENGINE = "django.contrib.gis.db.backends.postgis" if USE_POSTGIS else "django.db.backends.postgresql"
DATABASES = {
    "default": {
        "ENGINE": DB_ENGINE,
        "NAME": os.environ.get("DB_NAME", "sahayak_setu"),
        "USER": os.environ.get("DB_USER", os.environ.get("USER", "postgres")),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Private report storage — never exposed via static/media URLs directly
MEDIA_ROOT = BASE_DIR / "private_media"
MEDIA_URL = "/private-media-disabled/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Session & Cookie Security
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_USE_SESSIONS = False

# CORS
CORS_ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get("CORS_ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",") if o.strip()
]
CORS_ALLOW_CREDENTIALS = True

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "EXCEPTION_HANDLER": "core.exceptions.custom_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "login": "20/minute",
        "public_request": "10/minute",
        "ocr": "30/minute",
        "alert": "60/minute",
    },
}

# Celery & Channels
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    }
}

# Sahayak Setu Operational Policy Defaults (all configurable)
SAHAYAK_SETU = {
    "OCR_ADAPTER": os.environ.get("OCR_ADAPTER", "tesseract"),
    "OCR_MAX_FILE_SIZE_MB": int(os.environ.get("OCR_MAX_FILE_SIZE_MB", "10")),
    "OCR_MAX_PDF_PAGES": int(os.environ.get("OCR_MAX_PDF_PAGES", "10")),
    "OCR_CONFIDENCE_THRESHOLD": float(os.environ.get("OCR_CONFIDENCE_THRESHOLD", "0.75")),
    "MAPS_ADAPTER": os.environ.get("MAPS_ADAPTER", "simulated"),
    "OSRM_BASE_URL": os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org"),
    "NOTIFICATION_ADAPTER": os.environ.get("NOTIFICATION_ADAPTER", "simulated"),
    "NOTIFICATION_MAX_RETRIES": int(os.environ.get("NOTIFICATION_MAX_RETRIES", "3")),
    "INVENTORY_FRESHNESS_HOURS": int(os.environ.get("INVENTORY_FRESHNESS_HOURS", "24")),
    "RESERVATION_EXPIRY_MINUTES": int(os.environ.get("RESERVATION_EXPIRY_MINUTES", "45")),
    "GPS_STALE_MINUTES": int(os.environ.get("GPS_STALE_MINUTES", "5")),
    "PRE_ALERT_ETA_MINUTES": int(os.environ.get("PRE_ALERT_ETA_MINUTES", "10")),
    "REPORT_RETENTION_DAYS": int(os.environ.get("REPORT_RETENTION_DAYS", "30")),
    "SYNTHETIC_DEMO_BANNER": "SIMULATED DATA — NOT REAL MEDICAL AVAILABILITY",
}

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/portal/"
LOGOUT_REDIRECT_URL = "/login/"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "structured": {
            "format": "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "structured",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
}
