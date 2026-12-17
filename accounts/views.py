"""Flask blueprint for account authentication and JWT token endpoints."""

from django.contrib.auth import authenticate
from flask import Blueprint, g, jsonify, session

from accounts.models import User
from accounts.serializers import serialize_user, validate_registration
from accounts.tokens import (
    TokenValidationError,
    create_access_token,
    decode_jwt_token,
    issue_tokens_for_user,
    revoke_token_session,
    validate_jwt_refresh_token,
)
from campuslost.api import authenticated, csrf_required_for_form, request_data

accounts_api = Blueprint("accounts_api", __name__)


@accounts_api.post("/api/auth/register/")
@csrf_required_for_form
def register_view():
    if getattr(g, "current_user", None) is not None:
        return jsonify({"detail": "Zaten oturum açmışsınız."}), 400

    values = validate_registration(request_data())
    user = User.objects.create_user(**values)
    session.clear()
    session["user_id"] = user.pk
    tokens = issue_tokens_for_user(user)
    session["jwt_session_id"] = decode_jwt_token(
        tokens["access"],
        expected_type="access",
    )["sid"]
    return jsonify(
        {
            "detail": "Kaydınız başarıyla oluşturuldu.",
            "user": serialize_user(user),
            **tokens,
        }
    ), 201


@accounts_api.post("/api/auth/login/")
@csrf_required_for_form
def login_view():
    data = request_data()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    user = authenticate(request=None, username=email, password=password)
    if user is None:
        return jsonify({"detail": "E-posta adresi veya parola hatalı."}), 400
    if not user.is_active:
        return jsonify({"detail": "Bu hesap devre dışı bırakılmıştır."}), 403

    session.clear()
    session["user_id"] = user.pk
    tokens = issue_tokens_for_user(user)
    session["jwt_session_id"] = decode_jwt_token(
        tokens["access"],
        expected_type="access",
    )["sid"]
    return jsonify(
        {
            "detail": "Giriş başarılı.",
            "user": serialize_user(user),
            **tokens,
        }
    )


@accounts_api.post("/api/auth/token/")
def token_obtain_view():
    data = request_data()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    user = authenticate(request=None, username=email, password=password)
    if user is None:
        return jsonify({"detail": "E-posta adresi veya parola hatalı."}), 401
    if not user.is_active:
        return jsonify({"detail": "Bu hesap devre dışı bırakılmıştır."}), 403

    tokens = issue_tokens_for_user(user)
    return jsonify({"user": serialize_user(user), **tokens})


@accounts_api.post("/api/auth/token/refresh/")
def token_refresh_view():
    data = request_data()
    raw_refresh = str(data.get("refresh", "")).strip()
    if not raw_refresh:
        return jsonify({"refresh": ["Refresh token alanı zorunludur."]}), 400

    try:
        payload = validate_jwt_refresh_token(raw_refresh)
    except TokenValidationError:
        return (
            jsonify(
                {
                    "detail": "Refresh token geçersiz veya süresi dolmuş.",
                    "code": "token_not_valid",
                }
            ),
            401,
        )

    user = User.objects.filter(pk=payload["user_id"], is_active=True).first()
    if user is None:
        return (
            jsonify(
                {
                    "detail": "Token sahibi kullanıcı bulunamadı veya devre dışı.",
                    "code": "user_inactive",
                }
            ),
            401,
        )

    return jsonify(
        {
            "access": create_access_token(
                user,
                token_session_id=payload["sid"],
            ),
            "token_type": "Bearer",
        }
    )


@accounts_api.post("/api/auth/token/verify/")
def token_verify_view():
    data = request_data()
    raw_token = str(data.get("token", "")).strip()
    if not raw_token:
        return jsonify({"token": ["Token alanı zorunludur."]}), 400

    try:
        payload = decode_jwt_token(raw_token)
    except TokenValidationError:
        return (
            jsonify(
                {
                    "detail": "Token geçersiz veya süresi dolmuş.",
                    "code": "token_not_valid",
                }
            ),
            401,
        )

    return jsonify(
        {
            "valid": True,
            "token_type": payload["token_type"],
            "user_id": payload["user_id"],
            "role": payload.get("role"),
        }
    )


@accounts_api.post("/api/auth/logout/")
@authenticated
def logout_view():
    token_session_ids = {
        (getattr(g, "jwt_payload", None) or {}).get("sid"),
        session.get("jwt_session_id"),
    }
    for token_session_id in token_session_ids - {None}:
        revoke_token_session(token_session_id, user_id=g.current_user.pk)
    session.clear()
    return jsonify({"detail": "Oturumunuz kapatıldı."})


@accounts_api.get("/api/auth/me/")
@authenticated
def me_view():
    return jsonify(serialize_user(g.current_user))
