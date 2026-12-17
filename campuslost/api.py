"""Shared request validation and API errors for the Flask endpoints."""

from datetime import date
import hmac
from functools import wraps

from flask import g, jsonify, request, session


class ApiValidationError(Exception):
    def __init__(self, errors: dict[str, list[str]]):
        self.errors = errors
        super().__init__("API request validation failed")


def request_data() -> dict:
    if request.is_json:
        data = request.get_json()
        if not isinstance(data, dict):
            raise ApiValidationError(
                {"non_field_errors": ["JSON gövdesi bir nesne olmalıdır."]}
            )
        return data
    return request.form.to_dict()


def required_text(
    data: dict,
    field: str,
    label: str,
    *,
    max_length: int | None = None,
    trim: bool = False,
) -> str:
    value = data.get(field)
    if value is None or value == "":
        raise ApiValidationError({field: [f"{label} alanı zorunludur."]})
    if not isinstance(value, str):
        value = str(value)
    if trim:
        value = value.strip()
    if not value:
        raise ApiValidationError({field: [f"{label} alanı boş bırakılamaz."]})
    if max_length is not None and len(value) > max_length:
        raise ApiValidationError(
            {field: [f"Bu alan en fazla {max_length} karakter olabilir."]}
        )
    return value


def required_date(data: dict, field: str, label: str) -> date:
    value = data.get(field)
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value:
        raise ApiValidationError({field: [f"{label} alanı zorunludur."]})
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiValidationError({field: ["Tarih geçerli bir tarih olmalıdır."]}) from None


def optional_date_query(value: str | None, field: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiValidationError({field: ["Tarih geçerli bir tarih olmalıdır."]}) from None


def add_error(errors: dict[str, list[str]], field: str, message: str) -> None:
    errors.setdefault(field, []).append(message)


def raise_if_errors(errors: dict[str, list[str]]) -> None:
    if errors:
        raise ApiValidationError(errors)


def _csrf_token_matches_request() -> bool:
    cookie_token = request.cookies.get("csrftoken", "")
    session_token = session.get("csrf_token", "")
    header_token = request.headers.get("X-CSRFToken", "")
    return bool(
        cookie_token
        and session_token
        and header_token
        and hmac.compare_digest(cookie_token, session_token)
        and hmac.compare_digest(header_token, session_token)
    )


def _csrf_failure_response():
    return jsonify(
        {"detail": "CSRF doğrulaması başarısız. X-CSRFToken başlığını kontrol edin."}
    ), 403


def csrf_required_for_form(view):
    """Protect form-encoded authentication requests that establish cookie sessions."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not request.is_json and not _csrf_token_matches_request():
            return _csrf_failure_response()
        return view(*args, **kwargs)

    return wrapped


def authenticated(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = getattr(g, "current_user", None)
        if user is None:
            return jsonify({"detail": "Bu işlem için oturum açmalısınız."}), 403

        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and getattr(g, "auth_method", None) != "jwt"
        ):
            if not _csrf_token_matches_request():
                return _csrf_failure_response()

        return view(*args, **kwargs)

    return wrapped


def role_required(attribute: str, message: str):
    def decorator(view):
        @wraps(view)
        @authenticated
        def wrapped(*args, **kwargs):
            if not getattr(g.current_user, attribute, False):
                return jsonify({"detail": message}), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator
