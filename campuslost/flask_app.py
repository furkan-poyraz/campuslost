"""Flask application serving the CampusLost API over the existing Django ORM."""

import os
import secrets

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "campuslost.settings")

import django

django.setup()

from flask import Flask, g, jsonify, send_from_directory, session
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.http import Http404
from werkzeug.exceptions import BadRequest, MethodNotAllowed, NotFound

from accounts.middleware import authenticate_jwt_request, check_service_access_token
from accounts.models import User
from accounts.views import accounts_api
from campuslost.api import ApiValidationError
from campuslost.settings import is_weak_secret_key, parse_bool_env, resolve_secret_key
from campuslost.web import register_web
from items.views import items_api


def create_app(test_config: dict | None = None) -> Flask:
    overrides = dict(test_config or {})

    testing = bool(
        overrides.get("TESTING", getattr(settings, "TESTING", False))
    )
    debug = bool(
        overrides["DEBUG"]
        if "DEBUG" in overrides
        else (
            parse_bool_env("DJANGO_DEBUG", default=False)
            or parse_bool_env("FLASK_DEBUG", default=False)
        )
    )

    if "SECRET_KEY" in overrides:
        secret_key = str(overrides["SECRET_KEY"] or "").strip()
        if not secret_key:
            raise ImproperlyConfigured("SECRET_KEY boş olamaz.")
        if not debug and not testing and is_weak_secret_key(secret_key):
            raise ImproperlyConfigured(
                "SECRET_KEY yeterince güçlü değil. Yayın ortamında (DEBUG=False) "
                "en az 32 karakterli, tahmin edilemez ve gizli bir anahtar belirleyin."
            )
    else:
        secret_key = resolve_secret_key(
            "DJANGO_SECRET_KEY",
            debug=debug,
            testing=testing,
        )

    secure_cookies = not (debug or testing)

    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=secret_key,
        DEBUG=debug,
        TESTING=testing,
        SESSION_COOKIE_NAME="sessionid",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure_cookies,
    )
    for key, value in overrides.items():
        if key not in ("SECRET_KEY", "DEBUG", "TESTING"):
            app.config[key] = value

    @app.before_request
    def load_authenticated_user():
        g.current_user = None
        g.jwt_payload = None
        g.auth_method = None

        service_error = check_service_access_token()
        if service_error is not None:
            return service_error

        jwt_error = authenticate_jwt_request()
        if jwt_error is not None:
            return jwt_error

        if g.current_user is not None:
            return None

        user_id = session.get("user_id")
        if user_id is not None:
            g.current_user = User.objects.filter(pk=user_id, is_active=True).first()
            if g.current_user is not None:
                g.auth_method = "session"
        return None

    @app.after_request
    def set_csrf_cookie(response):
        csrf_token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
        response.set_cookie(
            "csrftoken",
            csrf_token,
            httponly=False,
            secure=not (app.config["DEBUG"] or app.config["TESTING"]),
            samesite="Lax",
            path="/",
        )
        return response

    @app.errorhandler(ApiValidationError)
    def handle_api_validation_error(error):
        return jsonify(error.errors), 400

    @app.errorhandler(PermissionDenied)
    def handle_permission_denied(error):
        return jsonify({"detail": str(error)}), 403

    @app.errorhandler(ValidationError)
    def handle_django_validation_error(error):
        return jsonify({"detail": error.messages}), 400

    @app.errorhandler(Http404)
    @app.errorhandler(NotFound)
    def handle_not_found(error):
        return jsonify({"detail": "İstenen kaynak bulunamadı."}), 404

    @app.errorhandler(BadRequest)
    def handle_bad_request(error):
        return jsonify({"detail": "İstek biçimi geçersiz veya JSON gövdesi hatalı."}), 400

    @app.errorhandler(MethodNotAllowed)
    def handle_method_not_allowed(error):
        return jsonify(
            {"detail": "Bu HTTP yöntemi bu uç noktada desteklenmiyor."}
        ), 405

    app.register_blueprint(accounts_api)
    app.register_blueprint(items_api)
    register_web(app)

    @app.get("/media/<path:filename>")
    def serve_media(filename):
        return send_from_directory(settings.MEDIA_ROOT, filename)

    return app


application = create_app()
