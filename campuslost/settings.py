"""Django settings for CampusLost project."""

import os
import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

MIN_SECRET_KEY_LENGTH = 32
_INSECURE_SECRET_KEYS = frozenset(
    {
        "campuslost-dev-secret-key-change-in-production-9f8e7d6c5b4a",
        "changeme",
        "secret",
        "secret-key",
        "django-insecure",
        "dev",
        "test",
    }
)


def parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("true", "1", "yes")


def is_weak_secret_key(value: str) -> bool:
    cleaned = (value or "").strip()
    if len(cleaned) < MIN_SECRET_KEY_LENGTH:
        return True
    lowered = cleaned.lower()
    if lowered in _INSECURE_SECRET_KEYS or lowered.startswith("django-insecure-"):
        return True
    if len(set(cleaned)) < 8:
        return True
    return False


def resolve_secret_key(
    env_var: str = "DJANGO_SECRET_KEY",
    *,
    debug: bool = False,
    testing: bool = False,
) -> str:
    """Ortam değişkeninden güvenli gizli anahtarı okur ve doğrular.

    - Yayın ortamında (debug=False ve testing=False) güçlü bir anahtar zorunludur;
      eksik, kısa veya bilinen zayıf anahtarlarda ImproperlyConfigured fırlatır.
    - Geliştirme (debug=True) veya test (testing=True) modunda anahtar verilmemişse
      kodda sabit bir anahtar tutmak yerine süreç başına kriptografik rastgele anahtar üretir.
    """
    value = os.environ.get(env_var, "").strip()
    if value:
        if not debug and not testing and is_weak_secret_key(value):
            raise ImproperlyConfigured(
                f"{env_var} yeterince güçlü değil. Yayın ortamında (DEBUG=False) "
                f"en az {MIN_SECRET_KEY_LENGTH} karakterli, tahmin edilemez ve gizli bir anahtar belirleyin."
            )
        return value

    if debug or testing:
        return secrets.token_urlsafe(48)

    raise ImproperlyConfigured(
        f"{env_var} ortam değişkeni ayarlanmamış. Yayın ortamında (DEBUG=False) "
        "güçlü ve gizli bir anahtar tanımlanması zorunludur."
    )


# Yayın ortamı güvenliği: DEBUG varsayılan olarak kapalıdır (False).
DEBUG = parse_bool_env("DJANGO_DEBUG", default=False)
TESTING = (
    parse_bool_env("CAMPUSLOST_TESTING", default=False)
    or os.environ.get("DJANGO_SETTINGS_MODULE") == "campuslost.test_settings"
)

SECRET_KEY = resolve_secret_key("DJANGO_SECRET_KEY", debug=DEBUG, testing=TESTING)

SECURITY_REGISTRATION_ALLOWLIST = frozenset(
    email.strip().lower()
    for email in os.environ.get("SECURITY_REGISTRATION_ALLOWLIST", "").split(",")
    if email.strip()
)
SECURITY_REGISTRATION_CODE = os.environ.get("SECURITY_REGISTRATION_CODE", "")

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "accounts.apps.AccountsConfig",
    "items.apps.ItemsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "campuslost.urls"

WSGI_APPLICATION = "campuslost.wsgi.application"
ASGI_APPLICATION = "campuslost.asgi.application"

DB_ENGINE = os.environ.get("DB_ENGINE") or "django.db.backends.sqlite3"
DB_NAME = os.environ.get("DB_NAME") or (
    str(BASE_DIR / "db.sqlite3")
    if DB_ENGINE == "django.db.backends.sqlite3"
    else ""
)

DATABASES = {
    "default": {
        "ENGINE": DB_ENGINE,
        "NAME": DB_NAME,
        "USER": os.environ.get("DB_USER", ""),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", ""),
        "PORT": os.environ.get("DB_PORT", ""),
    }
}

AUTH_USER_MODEL = "accounts.User"

# NFR-03: PBKDF2 parola hashleme
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "accounts.validators.CampusLostPasswordValidator",
    },
]

LANGUAGE_CODE = "tr"
TIME_ZONE = "Europe/Istanbul"
USE_I18N = True
USE_TZ = True

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# KH-03: Fotoğraf yükleme sınırları
MAX_PHOTO_UPLOAD_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_PHOTO_FORMATS = {"JPEG", "PNG", "WEBP"}

# Dış servis erişim engelleme filtresi (Servis Erişim Tokenı)
API_PATH_PREFIX = "/api/"
SERVICE_ACCESS_TOKEN = os.environ.get("SERVICE_ACCESS_TOKEN", "")
SERVICE_ACCESS_TOKEN_HEADER = os.environ.get(
    "SERVICE_ACCESS_TOKEN_HEADER", "X-Service-Token"
)
SERVICE_ACCESS_TOKEN_REQUIRED = os.environ.get(
    "SERVICE_ACCESS_TOKEN_REQUIRED",
    "True" if SERVICE_ACCESS_TOKEN else "False",
).lower() in ("true", "1", "yes")

# JWT ayarları (PyJWT)
_RAW_JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY", "").strip()
if _RAW_JWT_SIGNING_KEY:
    if not DEBUG and not TESTING and is_weak_secret_key(_RAW_JWT_SIGNING_KEY):
        raise ImproperlyConfigured(
            "JWT_SIGNING_KEY yeterince güçlü değil. Yayın ortamında (DEBUG=False) "
            f"en az {MIN_SECRET_KEY_LENGTH} karakterli, tahmin edilemez ve gizli bir anahtar belirleyin."
        )
    JWT_SIGNING_KEY = _RAW_JWT_SIGNING_KEY
else:
    JWT_SIGNING_KEY = SECRET_KEY
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_MINUTES = int(os.environ.get("JWT_ACCESS_TOKEN_MINUTES", "60"))
JWT_REFRESH_TOKEN_DAYS = int(os.environ.get("JWT_REFRESH_TOKEN_DAYS", "7"))
