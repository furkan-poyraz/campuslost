"""KH-01 parola politikası doğrulayıcısı."""

import string
from django.core.exceptions import ValidationError


def validate_strong_password(password: str) -> None:
    """Parolanın KH-01 kurallarını sağladığını doğrular.

    Kurallar:
    - En az 8 karakter
    - En az 1 büyük harf
    - En az 1 küçük harf
    - En az 1 rakam
    - En az 1 noktalama / özel karakter
    """
    errors: list[str] = []

    if not password or len(password) < 8:
        errors.append("Parola en az 8 karakter uzunluğunda olmalıdır.")
    if not any(ch.isupper() for ch in password):
        errors.append("Parola en az bir büyük harf içermelidir.")
    if not any(ch.islower() for ch in password):
        errors.append("Parola en az bir küçük harf içermelidir.")
    if not any(ch.isdigit() for ch in password):
        errors.append("Parola en az bir rakam içermelidir.")
    if not any(ch in string.punctuation for ch in password):
        errors.append("Parola en az bir noktalama işareti içermelidir.")

    if errors:
        raise ValidationError(errors)


class CampusLostPasswordValidator:
    """Django AUTH_PASSWORD_VALIDATORS uyumlu doğrulayıcı."""

    def validate(self, password, user=None):
        validate_strong_password(password)

    def get_help_text(self):
        return (
            "Parolanız en az 8 karakter olmalı; en az bir büyük harf, bir küçük harf, "
            "bir rakam ve bir noktalama işareti içermelidir."
        )
