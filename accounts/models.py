"""Kullanıcı ve rol modelleri (KH-01, Tablo 2)."""

import uuid

from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.db import models
from django.db.models.lookups import LessThanOrEqual
from django.db.models.functions import Length

from campuslost.text_limits import MAX_FREE_TEXT_LENGTH

class UserRole(models.TextChoices):
    STUDENT_STAFF = "student_staff", "Öğrenci/Personel"
    SECURITY = "security", "Güvenlik Görevlisi"


class UserManager(BaseUserManager):
    """E-posta tabanlı kullanıcı yöneticisi."""

    def create_user(
        self,
        email: str,
        password: str | None = None,
        full_name: str = "",
        role: str = UserRole.STUDENT_STAFF,
        **extra_fields,
    ):
        if not email:
            raise ValueError("E-posta adresi zorunludur.")
        normalized_email = self.normalize_email(email).strip().lower()
        user = self.model(
            email=normalized_email,
            full_name=full_name.strip(),
            role=role,
            **extra_fields,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", UserRole.SECURITY)
        extra_fields.setdefault("full_name", "Sistem Yöneticisi")
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser için is_staff=True olmalıdır.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser için is_superuser=True olmalıdır.")
        return self.create_user(email=email, password=password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """CampusLost kullanıcısı (Öğrenci/Personel veya Güvenlik Görevlisi)."""

    email = models.EmailField("E-posta", unique=True, max_length=254)
    full_name = models.CharField("Ad Soyad", max_length=MAX_FREE_TEXT_LENGTH)
    role = models.CharField(
        "Rol",
        max_length=20,
        choices=UserRole.choices,
        default=UserRole.STUDENT_STAFF,
        db_index=True,
    )
    is_active = models.BooleanField("Aktif", default=True)
    is_staff = models.BooleanField("Yönetim Paneli Erişimi", default=False)
    created_at = models.DateTimeField("Kayıt Tarihi", auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        verbose_name = "Kullanıcı"
        verbose_name_plural = "Kullanıcılar"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("full_name"), MAX_FREE_TEXT_LENGTH
                ),
                name="user_full_name_lte_140",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.email})"

    @property
    def is_student_staff(self) -> bool:
        return self.role == UserRole.STUDENT_STAFF

    @property
    def is_security_officer(self) -> bool:
        return self.role == UserRole.SECURITY


class JWTTokenSession(models.Model):
    """Access and refresh tokens issued together and revoked together."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="jwt_token_sessions",
    )
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(blank=True, null=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "JWT token oturumu"
        verbose_name_plural = "JWT token oturumları"
