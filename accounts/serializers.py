"""JSON representation and validation for account API payloads."""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from accounts.models import User, UserRole
from accounts.validators import validate_strong_password
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from campuslost.api import (
    ApiValidationError,
    add_error,
    raise_if_errors,
    required_text,
)


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "role_display": user.get_role_display(),
    }


def validate_registration(data: dict) -> dict:
    errors = {}
    try:
        full_name = required_text(
            data,
            "full_name",
            "Ad Soyad",
            max_length=MAX_FREE_TEXT_LENGTH,
            trim=True,
        )
    except ApiValidationError as error:
        errors.update(error.errors)
        full_name = ""

    try:
        email = required_text(
            data, "email", "E-posta", max_length=254, trim=True
        ).lower()
        validate_email(email)
    except ApiValidationError as error:
        errors.update(error.errors)
        email = ""
    except ValidationError:
        add_error(errors, "email", "Geçerli bir e-posta adresi giriniz.")

    if email and User.objects.filter(email__iexact=email).exists():
        add_error(errors, "email", "Bu e-posta adresi ile kayıtlı bir hesap zaten var.")

    try:
        password = required_text(data, "password", "Parola")
    except ApiValidationError as error:
        errors.update(error.errors)
        password = ""

    try:
        password_confirm = required_text(data, "password_confirm", "Parola tekrarı")
    except ApiValidationError as error:
        errors.update(error.errors)
        password_confirm = ""

    if password:
        try:
            validate_strong_password(password)
        except ValidationError as error:
            errors["password"] = error.messages

    if password and password_confirm and password != password_confirm:
        add_error(
            errors,
            "password_confirm",
            "Girilen parolalar birbiriyle eşleşmiyor.",
        )

    raise_if_errors(errors)
    return {
        "full_name": full_name,
        "email": email,
        "password": password,
        "role": UserRole.STUDENT_STAFF,
    }
