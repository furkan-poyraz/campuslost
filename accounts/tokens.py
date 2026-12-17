"""PyJWT tabanlı access & refresh token üretimi ve doğrulama yardımcıları."""

from datetime import datetime, timedelta, timezone
import uuid

from django.conf import settings
from django.utils import timezone as django_timezone
import jwt

from accounts.models import JWTTokenSession


class TokenValidationError(Exception):
    """JWT doğrulama hatası."""


def _signing_key() -> str:
    key = (getattr(settings, "JWT_SIGNING_KEY", None) or settings.SECRET_KEY or "").strip()
    if not key:
        raise RuntimeError("JWT imza anahtarı (JWT_SIGNING_KEY / DJANGO_SECRET_KEY) ayarlanmamış.")
    return key


def _algorithm() -> str:
    return getattr(settings, "JWT_ALGORITHM", "HS256")


def _access_lifetime() -> timedelta:
    minutes = int(getattr(settings, "JWT_ACCESS_TOKEN_MINUTES", 60))
    return timedelta(minutes=minutes)


def _refresh_lifetime() -> timedelta:
    days = int(getattr(settings, "JWT_REFRESH_TOKEN_DAYS", 7))
    return timedelta(days=days)


def _create_token_session(user, expires_at: datetime) -> str:
    token_session = JWTTokenSession.objects.create(
        user=user,
        expires_at=expires_at,
    )
    return str(token_session.pk)


def create_access_token(
    user,
    *,
    lifetime: timedelta | None = None,
    token_session_id: str | uuid.UUID | None = None,
) -> str:
    """Kullanıcı için imzalı JWT access token üretir."""
    now = datetime.now(timezone.utc)
    exp = now + (lifetime if lifetime is not None else _access_lifetime())
    session_id = token_session_id or _create_token_session(
        user,
        now + _refresh_lifetime(),
    )
    payload = {
        "token_type": "access",
        "user_id": user.pk,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
        "sid": str(session_id),
    }
    return jwt.encode(payload, _signing_key(), algorithm=_algorithm())


def create_refresh_token(
    user,
    *,
    lifetime: timedelta | None = None,
    token_session_id: str | uuid.UUID | None = None,
) -> str:
    """Kullanıcı için imzalı JWT refresh token üretir."""
    now = datetime.now(timezone.utc)
    exp = now + (lifetime if lifetime is not None else _refresh_lifetime())
    session_id = token_session_id or _create_token_session(user, exp)
    payload = {
        "token_type": "refresh",
        "user_id": user.pk,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
        "sid": str(session_id),
    }
    return jwt.encode(payload, _signing_key(), algorithm=_algorithm())


def issue_tokens_for_user(user) -> dict:
    """Verilen kullanıcı için JWT access ve refresh token çifti üretir."""
    session_id = _create_token_session(
        user,
        datetime.now(timezone.utc) + _refresh_lifetime(),
    )
    return {
        "access": create_access_token(user, token_session_id=session_id),
        "refresh": create_refresh_token(user, token_session_id=session_id),
        "token_type": "Bearer",
    }


def revoke_token_session(session_id: str, *, user_id: int) -> None:
    """Revoke every access and refresh token issued in the same login session."""
    try:
        parsed_session_id = uuid.UUID(str(session_id))
    except (TypeError, ValueError) as exc:
        raise TokenValidationError("Token oturumu geçersiz.") from exc

    JWTTokenSession.objects.filter(
        pk=parsed_session_id,
        user_id=user_id,
        revoked_at__isnull=True,
    ).update(revoked_at=django_timezone.now())


def decode_jwt_token(raw_token: str, *, expected_type: str | None = None) -> dict:
    """Ham JWT metnini doğrular ve payload sözlüğünü döndürür."""
    if not raw_token or not isinstance(raw_token, str):
        raise TokenValidationError("Token geçersiz.")
    try:
        payload = jwt.decode(
            raw_token,
            _signing_key(),
            algorithms=[_algorithm()],
            options={"require": ["exp", "token_type", "user_id", "sid"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenValidationError("Token süresi dolmuş.") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenValidationError("Token geçersiz.") from exc

    token_type = payload.get("token_type")
    if expected_type is not None and token_type != expected_type:
        raise TokenValidationError(f"Yalnızca {expected_type} token kabul edilir.")
    if payload.get("user_id") is None:
        raise TokenValidationError("Token kullanıcı kimliği içermiyor.")
    try:
        session_id = uuid.UUID(str(payload["sid"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise TokenValidationError("Token oturumu geçersiz.") from exc
    active_session = JWTTokenSession.objects.filter(
        pk=session_id,
        user_id=payload["user_id"],
        revoked_at__isnull=True,
        expires_at__gt=django_timezone.now(),
    ).exists()
    if not active_session:
        raise TokenValidationError("Token oturumu iptal edilmiş veya süresi dolmuş.")
    return payload


def validate_jwt_access_token(raw_token: str) -> dict:
    """Ham JWT metninin geçerli bir 'access' token olduğunu doğrular."""
    return decode_jwt_token(raw_token, expected_type="access")


def validate_jwt_refresh_token(raw_token: str) -> dict:
    """Ham JWT metninin geçerli bir 'refresh' token olduğunu doğrular."""
    return decode_jwt_token(raw_token, expected_type="refresh")
