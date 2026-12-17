"""Flask API için dış servis erişim tokenı ve JWT Bearer filtreleme katmanı."""

import hmac

from django.conf import settings
from flask import g, jsonify, request

from accounts.models import User
from accounts.tokens import TokenValidationError, validate_jwt_access_token

JWT_HEADER_IGNORED_PATHS = (
    "/api/auth/login/",
    "/api/auth/token/",
    "/api/auth/token/refresh/",
    "/api/auth/token/verify/",
)


def _is_api_request(path: str) -> bool:
    prefix = getattr(settings, "API_PATH_PREFIX", "/api/")
    return path.startswith(prefix)


def _normalize_path(path: str) -> str:
    return path if path.endswith("/") else f"{path}/"


def check_service_access_token():
    """Dış servislerden doğrudan erişimi engellemek için X-Service-Token kontrolü."""
    if request.method == "OPTIONS" or not _is_api_request(request.path):
        return None

    expected_token = getattr(settings, "SERVICE_ACCESS_TOKEN", "")
    is_required = getattr(
        settings,
        "SERVICE_ACCESS_TOKEN_REQUIRED",
        bool(expected_token),
    )
    if not is_required:
        return None

    if not expected_token:
        return (
            jsonify(
                {
                    "detail": "Servis erişim tokenı sunucuda yapılandırılmamış.",
                    "code": "service_token_not_configured",
                }
            ),
            503,
        )

    header_name = getattr(settings, "SERVICE_ACCESS_TOKEN_HEADER", "X-Service-Token")
    provided_token = request.headers.get(header_name, "")
    if not provided_token or not hmac.compare_digest(
        str(provided_token), str(expected_token)
    ):
        return (
            jsonify(
                {
                    "detail": "Geçersiz veya eksik servis erişim tokenı. Dış servis erişimi engellendi.",
                    "code": "invalid_service_token",
                }
            ),
            403,
        )
    return None


def authenticate_jwt_request():
    """Authorization: Bearer <access_token> başlığı varsa JWT ile kimlik doğrular.

    - Başlık yoksa `None` döner (mevcut oturum mekanizmasına devam edilir).
    - Başlık varsa geçersiz, süresi dolmuş, refresh tipinde veya pasif kullanıcıya
      ait tokenlar HTTP 401 ile engellenir.
    """
    if request.method == "OPTIONS" or not _is_api_request(request.path):
        return None

    ignored_paths = {_normalize_path(p) for p in JWT_HEADER_IGNORED_PATHS}
    if _normalize_path(request.path) in ignored_paths:
        return None

    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header:
        return None

    parts = auth_header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        response = jsonify(
            {
                "detail": "Kimlik doğrulama için geçerli bir Bearer access token gereklidir.",
                "code": "token_not_valid",
            }
        )
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
        return response

    try:
        payload = validate_jwt_access_token(parts[1])
    except TokenValidationError:
        response = jsonify(
            {
                "detail": "Access token geçersiz veya süresi dolmuş.",
                "code": "token_not_valid",
            }
        )
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
        return response

    user = User.objects.filter(pk=payload["user_id"], is_active=True).first()
    if user is None:
        response = jsonify(
            {
                "detail": "Token sahibi kullanıcı bulunamadı veya devre dışı.",
                "code": "user_inactive",
            }
        )
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
        return response

    g.current_user = user
    g.jwt_payload = payload
    g.auth_method = "jwt"
    return None
