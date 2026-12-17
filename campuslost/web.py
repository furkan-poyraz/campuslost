"""CampusLost HTML arayüzü: Jinja şablonlarının (campuslost/templates) Flask rotaları.

register_web(app) rotaları doğrudan uygulamaya kaydeder (Blueprint yok): şablonlardaki
url_for('login') gibi çağrılar uç adlarıyla birebir çalışır. JSON API (/api/...) bu modülden
etkilenmez; oradaki başlık tabanlı CSRF ve rol denetimi aynen geçerlidir.

Bu modül kimlik/rol/CSRF/girdi doğrulamasını yapar, veriyi main'in mevcut servislerinden alır
(items.services, items.serializers, accounts.serializers). Main'de karşılığı olmayan işlemler
(talep, onay/ret, düzenleme, silme, kayıp ilanı fotoğrafı) web_store.py köprüsü üzerinden
store_*.py modüllerine gider; iş kuralı hatası (IslemHatasi) flash olarak gösterilir, yetki
hatası (PermissionDenied) 403 olur (500 verilmez).
"""

import hmac
import secrets
from datetime import date, datetime
from functools import wraps

from django.contrib.auth import authenticate
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.utils import timezone
from flask import (
    Response,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from markupsafe import escape

from accounts.models import User, UserRole
from accounts.serializers import validate_registration
from campuslost import web_adapter as uyarlayici
from campuslost import web_store
from campuslost.api import ApiValidationError, required_text
from campuslost.store_lost import MAX_LOST_IMAGES
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.archive_excel import monthly_archive_ledger_rows
from items.constants import (
    FoundItemReportStatus,
    InventoryStatus,
    ItemCategory,
    NotificationType,
    normalize_choice_value,
)
from items.report_pdf import format_month_tr
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemListing,
)
from items.serializers import validate_inventory, validate_lost_listing
from items.services import (
    CLAIM_PROOF_MAX_LENGTH,
    CLAIM_PROOF_MIN_LENGTH,
    approve_found_item_report,
    create_found_item_report,
    create_inventory_item,
    create_lost_listing,
    record_inventory_for_found_report,
    send_found_report_delivery_notification,
    update_lost_listing_status,
    validate_claim_proof_text,
    validate_claim_rejection_reason,
)

GIRIS_MESAJI = "Bu sayfayı kullanmak için giriş yapmalısınız."
CSRF_MESAJI = "Güvenlik doğrulaması (CSRF) başarısız. Sayfayı yenileyip tekrar deneyin."
ROL_MESAJLARI = {
    "is_security_officer": "Bu sayfaya yalnızca Güvenlik Görevlisi erişebilir.",
    "is_student_staff": "Bu işlem yalnızca Öğrenci/Personel içindir.",
}
TALEP_EN_AZ = CLAIM_PROOF_MIN_LENGTH
TALEP_EN_FAZLA = CLAIM_PROOF_MAX_LENGTH


# ---------------------------------------------------------------------------
# Jinja filtreleri / global'leri
# ---------------------------------------------------------------------------
def tarih(deger):
    """d.m.Y biçiminde tarih."""
    if isinstance(deger, date):
        return deger.strftime("%d.%m.%Y")
    return ""


def tarih_saat(deger):
    """d.m.Y H:i biçiminde tarih ve saat. Saati olmayan date için ''."""
    if isinstance(deger, datetime):
        return deger.strftime("%d.%m.%Y %H:%M")
    return ""


# JS dizgesi kaçış tablosu: tehlikeli karakterler \uXXXX biçimine çevrilir.
_JS_KACIS = {
    ord("\\"): "\\u005C",
    ord("'"): "\\u0027",
    ord('"'): "\\u0022",
    ord(">"): "\\u003E",
    ord("<"): "\\u003C",
    ord("&"): "\\u0026",
    ord("="): "\\u003D",
    ord("-"): "\\u002D",
    ord(";"): "\\u003B",
    ord("`"): "\\u0060",
    0x2028: "\\u2028",
    0x2029: "\\u2029",
}
_JS_KACIS.update((z, "\\u%04X" % z) for z in list(range(32)) + list(range(0x7F, 0xA0)))


def js_kacis(deger):
    """JS dizgesi içinde güvenli metin. Düz str döner; HTML kaçışı yine uygulanır."""
    return str(deger).translate(_JS_KACIS)


def csrf_token():
    """Oturumdaki CSRF belirteci; yoksa üretilip oturuma yazılır (JSON API çerezindekiyle aynı değer)."""
    belirtec = session.get("csrf_token")
    if not belirtec:
        belirtec = secrets.token_urlsafe(32)
        session["csrf_token"] = belirtec
    return belirtec


def _csrf_gecerli():
    gelen = request.form.get("csrf_token", "")
    beklenen = session.get("csrf_token", "")
    return bool(gelen and beklenen) and hmac.compare_digest(gelen.encode("utf-8"), beklenen.encode("utf-8"))


# ---------------------------------------------------------------------------
# Ortak yardımcılar
# ---------------------------------------------------------------------------
def _yasak(mesaj):
    govde = "<!doctype html><html lang=\"tr\"><head><meta charset=\"utf-8\"><title>403</title></head><body><p>%s</p><p><a href=\"%s\">Ana sayfa</a></p></body></html>"
    return Response(govde % (escape(mesaj), escape(url_for("index"))), status=403, mimetype="text/html")


def erisim(rol=None):
    """Giriş + (varsa) rol + (POST ise) CSRF denetimi. Anonim -> '/' yönlendirmesi, rol/CSRF hatası -> 403."""

    def dekor(gorunum):
        @wraps(gorunum)
        def sarmal(*args, **kwargs):
            kullanici = getattr(g, "current_user", None)
            if kullanici is None:
                flash(GIRIS_MESAJI, "error")
                return redirect(url_for("index"))
            if rol and not getattr(kullanici, rol, False):
                return _yasak(ROL_MESAJLARI[rol])
            if request.method == "POST" and not _csrf_gecerli():
                return _yasak(CSRF_MESAJI)
            return gorunum(*args, **kwargs)

        return sarmal

    return dekor


def _csrf_zorunlu(gorunum):
    @wraps(gorunum)
    def sarmal(*args, **kwargs):
        if not _csrf_gecerli():
            return _yasak(CSRF_MESAJI)
        return gorunum(*args, **kwargs)

    return sarmal


def _profil_bas_harfi(ad):
    ilk = ad[0]
    return {"i": "İ", "ı": "I"}.get(ilk, ilk.upper())


def _sayfa(sablon, **baglam):
    """Kişiye özel sayfa: tarayıcı/ara belleğin sayfayı saklamaması için no-store."""
    kullanici = getattr(g, "current_user", None)
    if kullanici is not None:
        ad = (getattr(kullanici, "full_name", "") or "").strip() or getattr(kullanici, "email", "") or "Kullanıcı"
        rol = "Güvenlik Görevlisi" if getattr(kullanici, "is_security_officer", False) else "Öğrenci / Kullanıcı"
        baglam.setdefault("profile_name", ad)
        baglam.setdefault("profile_initial", _profil_bas_harfi(ad))
        baglam.setdefault("profile_role", rol)
    yanit = make_response(render_template(sablon, **baglam))
    yanit.headers["Cache-Control"] = "no-store"
    return yanit


def _etiketle(mesaj, etiket):
    if etiket and etiket.lower() not in mesaj.lower():
        return "%s: %s" % (etiket, mesaj)
    return mesaj


def _mesajlar(hatalar, etiketler):
    """{alan: [mesaj]} sözlüğünü kullanıcıya gösterilecek düz mesaj listesine çevirir."""
    return [_etiketle(m, etiketler.get(alan)) for alan, ms in hatalar.items() for m in ms]


def _hatalari_goster(mesajlar):
    for mesaj in mesajlar:
        flash(mesaj, "error")


def _metin(form, alan, etiket, hatalar, en_fazla=None):
    """Zorunlu metin alanı (main'in required_text kuralları); hata varsa hatalar listesine ekler."""
    try:
        return required_text(form, alan, etiket, max_length=en_fazla, trim=True)
    except ApiValidationError as hata:
        hatalar.extend(_mesajlar(hata.errors, {alan: etiket}))
        return ""


def _kategori(form, hatalar):
    ana = uyarlayici.kategori_ana(form.get("category", ""))
    if ana not in ItemCategory.values:
        hatalar.append("Geçerli bir kategori seçiniz.")
    return ana


def _dosyalar(alan):
    return [f for f in request.files.getlist(alan) if f and f.filename]


def _yukleme(dosya):
    return SimpleUploadedFile(dosya.filename, dosya.read(), content_type=dosya.mimetype)


def _kopru(islem, basari, hedef, **kwargs):
    """Köprü fonksiyonunu çağırır; iş kuralı hatasında hata mesajı, yetki hatasında 403 gösterir (500 yok)."""
    try:
        islem(**kwargs)
    except web_store.IslemHatasi as hata:
        flash(str(hata), "error")
    except PermissionDenied as hata:
        return _yasak(str(hata) or "Bu işlem için yetkiniz yok.")
    else:
        flash(basari, "success")
    return redirect(url_for(hedef))


# ---------------------------------------------------------------------------
# Giriş sayfası ve kimlik doğrulama
# ---------------------------------------------------------------------------
def index():
    aktif = "register" if request.args.get("tab") == "register" else "login"
    aktif_kayit_rolu = (
        UserRole.SECURITY
        if request.args.get("user_type") == UserRole.SECURITY
        else UserRole.STUDENT_STAFF
    )
    aktif_giris = (
        UserRole.SECURITY
        if request.args.get("role") == UserRole.SECURITY
        else UserRole.STUDENT_STAFF
    )
    return render_template(
        "index.html",
        active_tab=aktif,
        active_register_role=aktif_kayit_rolu,
        active_login_role=aktif_giris,
    )


@_csrf_zorunlu
def login():
    login_role = str(request.form.get("login_role", UserRole.STUDENT_STAFF)).strip()
    if login_role not in UserRole.values:
        flash("Lütfen giriş türünüzü seçiniz.", "error")
        return redirect(url_for("index"))
    giris_yolu = (
        url_for("index", role=login_role)
        if login_role == UserRole.SECURITY
        else url_for("index")
    )

    eposta = str(request.form.get("email", "")).strip().lower()
    parola = str(request.form.get("password", ""))
    kullanici = authenticate(request=None, username=eposta, password=parola)
    if kullanici is None:
        flash("E-posta adresi veya parola hatalı.", "error")
        return redirect(giris_yolu)
    if not kullanici.is_active:
        flash("Bu hesap devre dışı bırakılmıştır.", "error")
        return redirect(giris_yolu)
    if kullanici.role != login_role:
        flash("Bu hesap seçilen giriş türüyle eşleşmiyor.", "error")
        return redirect(giris_yolu)
    session.clear()
    session["user_id"] = kullanici.pk
    return redirect(url_for("admin_dashboard" if kullanici.is_security_officer else "user_home"))


@_csrf_zorunlu
def register():
    if getattr(g, "current_user", None) is not None:
        flash("Zaten oturum açmışsınız.", "error")
        return redirect(url_for("user_home"))
    form = request.form
    requested_role = str(
        form.get("user_type", UserRole.STUDENT_STAFF)
    ).strip()
    role_options = {
        "ogrenci": UserRole.STUDENT_STAFF,
        "personel": UserRole.STUDENT_STAFF,
        "student_staff": UserRole.STUDENT_STAFF,
        "security": UserRole.SECURITY,
    }
    if requested_role not in role_options:
        flash("Geçerli bir hesap türü seçiniz.", "error")
        return redirect(url_for("index", tab="register"))
    requested_role = role_options[requested_role]
    kayit_yolu = url_for(
        "index",
        tab="register",
        **(
            {"user_type": UserRole.SECURITY}
            if requested_role == UserRole.SECURITY
            else {}
        ),
    )

    parola = str(form.get("password", ""))
    adlar = (str(form.get("first_name", "")).strip(), str(form.get("last_name", "")).strip())
    veri = {
        "full_name": " ".join(a for a in adlar if a),
        "email": form.get("email", ""),
        "password": parola,
        "password_confirm": form.get("password_confirm", parola),  # şablonda tekrar alanı yok
    }
    etiketler = {"full_name": "Ad Soyad", "email": "E-posta", "password": "Parola", "password_confirm": "Parola tekrarı"}
    try:
        degerler = validate_registration(veri)
        if requested_role == UserRole.SECURITY:
            allowlist = {
                str(email).strip().lower()
                for email in getattr(
                    settings,
                    "SECURITY_REGISTRATION_ALLOWLIST",
                    frozenset(),
                )
            }
            registration_code = getattr(settings, "SECURITY_REGISTRATION_CODE", "")
            supplied_code = str(form.get("security_registration_code", ""))
            if (
                degerler["email"].lower() not in allowlist
                or not registration_code
                or not hmac.compare_digest(supplied_code, registration_code)
            ):
                flash(
                    "Güvenlik Görevlisi kaydı için onaylı e-posta ve geçerli kayıt kodu gereklidir.",
                    "error",
                )
                return redirect(kayit_yolu)
        degerler["role"] = requested_role
        User.objects.create_user(**degerler)
    except ApiValidationError as hata:
        _hatalari_goster(_mesajlar(hata.errors, etiketler))
        return redirect(kayit_yolu)
    except IntegrityError:
        flash("Bu e-posta adresi ile kayıtlı bir hesap zaten var.", "error")
        return redirect(kayit_yolu)
    flash("Kayıt işleminiz tamamlandı. Şimdi giriş yapabilirsiniz.", "success")
    return redirect(url_for("index"))


@_csrf_zorunlu
def logout():
    session.clear()
    flash("Çıkış yapıldı.", "success")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Öğrenci / personel sayfası ve işlemleri
# ---------------------------------------------------------------------------
@erisim("is_student_staff")
def user_home():
    kullanici = g.current_user
    notification_id = request.args.get("notification_id", type=int)
    open_item_id = request.args.get("open_item", type=int)
    if notification_id:
        notification_qs = ItemMatchNotification.objects.filter(
            pk=notification_id,
            recipient=kullanici,
        )
        if open_item_id:
            notification_qs = notification_qs.filter(found_item_id=open_item_id)
        notification = notification_qs.first()
        if notification and notification.read_at is None:
            notification.read_at = timezone.now()
            notification.save(update_fields=["read_at"])
    notifications = list(
        ItemMatchNotification.objects.filter(
            recipient=kullanici, hidden_by_recipient=False
        )
        .select_related("found_item", "found_report")
    )
    arg = request.args
    tur = arg.get("post_type", "found").strip()
    if tur not in ("found", "lost"):
        tur = "found"
    onek = "lost" if tur == "lost" else "found"
    q = arg.get("%s_q" % onek, arg.get("q", "")).strip()
    kategori = arg.get("%s_category" % onek, arg.get("category", "")).strip()
    konum = arg.get("%s_location" % onek, arg.get("location", "")).strip()
    tarih_str = arg.get("%s_date" % onek, arg.get("date", "")).strip()
    durum = arg.get("%s_status" % onek, arg.get("status", "")).strip()
    if len(q) > MAX_FREE_TEXT_LENGTH:
        flash(
            "Arama en fazla %d karakter olabilir." % MAX_FREE_TEXT_LENGTH,
            "error",
        )
        return redirect(url_for("user_home"))

    secili_tarih = None
    tarih_gecerli = True
    if tarih_str:
        try:
            secili_tarih = date.fromisoformat(tarih_str)
        except ValueError:
            tarih_gecerli = False

    tum_kayiplar = uyarlayici.tum_kayip_ilanlari()
    bulanlar = web_store.lost_item_finders([i["id"] for i in tum_kayiplar])
    for ilan in tum_kayiplar:
        ilan["found_by"] = bulanlar.get(ilan["id"])
    benim = [
        ilan for ilan in tum_kayiplar
        if ilan["owner"]["id"] == kullanici.pk
    ]
    akis_kayiplar = [
        ilan for ilan in tum_kayiplar
        if ilan["owner"]["id"] != kullanici.pk
    ]
    ilanlar = []
    if tarih_gecerli:
        if tur != "lost":
            ilanlar += uyarlayici.katalog_ilanlari(
                q=q, category=kategori, location=konum, exact_date=secili_tarih, status=durum
            )
        if tur != "found":
            ilanlar += uyarlayici.kayip_ilanlari_suz(
                akis_kayiplar, q=q, category=kategori, location=konum, exact_date=secili_tarih, status=durum
            )
    benim_bulduklarim = [
        {
            "id": r.pk,
            "title": r.item_name,
            "category": uyarlayici.kategori_sablon(r.category),
            "location": r.found_location,
            "found_date": r.found_date,
            "description": r.description,
            "status": r.status,
            "created_at": uyarlayici.yerel_zaman(r.created_at),
        }
        for r in FoundItemReport.objects.filter(
            reporter=kullanici, hidden_by_reporter=False
        ).order_by("-created_at", "-id")
    ]
    sahiplik_talepleri = web_store.list_user_claims(kullanici.pk)
    talepler_esya_idye_gore = {
        c.item_id: {"id": c.pk, "status": c.status}
        for c in ClaimRequest.objects.filter(user=kullanici)
    }
    for t in sahiplik_talepleri:
        talepler_esya_idye_gore[t["item"]["id"]] = t
    return _sayfa(
        "user-home.html",
        items=ilanlar,
        my_items=benim,
        my_claims=sahiplik_talepleri,
        user_claims_by_item=talepler_esya_idye_gore,
        my_found_reports=benim_bulduklarim,
        notifications=notifications,
        unread_notification_count=sum(1 for n in notifications if n.read_at is None),
        user_claimed_item_ids=list(talepler_esya_idye_gore),
        found_my_items_count=sum(1 for i in benim if i["found_by"]),
    )


@erisim("is_student_staff")
def create_lost_report():
    form = request.form
    dosyalar = _dosyalar("images")
    if len(dosyalar) > MAX_LOST_IMAGES:
        flash("Yalnızca bir fotoğraf yükleyebilirsiniz.", "error")
        return redirect(url_for("user_home"))
    veri = {
        "item_name": form.get("title", ""),
        "category": uyarlayici.kategori_ana(form.get("category", "")),
        "lost_date": form.get("lost_date", ""),
        "estimated_location": form.get("location", ""),
        "description": form.get("description", ""),
    }
    etiketler = {
        "item_name": "Eşya adı", "category": "Kategori", "lost_date": "Kaybolma tarihi",
        "estimated_location": "Tahmini konum", "description": "Açıklama",
    }
    try:
        degerler = validate_lost_listing(veri)
        ilan = create_lost_listing(owner=g.current_user, **degerler)
    except ApiValidationError as hata:
        _hatalari_goster(_mesajlar(hata.errors, etiketler))
        return redirect(url_for("user_home"))
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("user_home"))
    if dosyalar:
        try:
            web_store.attach_lost_images(ilan.pk, user=g.current_user, files=[_yukleme(d) for d in dosyalar])
        except web_store.IslemHatasi as hata:
            flash("İlan oluşturuldu ancak fotoğraflar kaydedilemedi: %s" % hata, "error")
            return redirect(url_for("user_home"))
        except ValidationError as hata:
            flash("İlan oluşturuldu ancak fotoğraflar kaydedilemedi: %s" % hata.messages[0], "error")
            return redirect(url_for("user_home"))
    flash("Kayıp eşya bildirimi oluşturuldu.", "success")
    return redirect(url_for("user_home"))


@erisim("is_student_staff")
def delete_user_item(item_id):
    return _kopru(web_store.delete_user_item, "İlanınız kaldırıldı.", "user_home", item_id=item_id, user=g.current_user)


@erisim("is_student_staff")
def edit_user_item(item_id):
    form = request.form
    hatalar = []
    alanlar = {
        "item_name": _metin(
            form, "title", "Eşya adı", hatalar, MAX_FREE_TEXT_LENGTH
        ),
        "category": _kategori(form, hatalar),
        "estimated_location": _metin(
            form, "location", "Tahmini konum", hatalar, MAX_FREE_TEXT_LENGTH
        ),
        "description": _metin(
            form, "description", "Açıklama", hatalar, MAX_FREE_TEXT_LENGTH
        ),
    }
    if hatalar:
        _hatalari_goster(hatalar)
        return redirect(url_for("user_home"))
    dosyalar = [_yukleme(d) for d in _dosyalar("new_images")]
    remove_image = request.form.get("remove_image") == "1"
    return _kopru(
        web_store.edit_user_item, "İlanınız güncellendi.", "user_home",
        item_id=item_id, user=g.current_user, fields=alanlar, new_images=dosyalar,
        remove_image=remove_image,
    )


@erisim("is_student_staff")
def claim_item(item_id):
    try:
        kanit = validate_claim_proof_text(request.form.get("proof_text", ""))
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("user_home"))
    return _kopru(
        web_store.claim_item, "Sahiplik talebiniz Güvenlik Birimi'ne iletildi.", "user_home",
        item_id=item_id, user=g.current_user, proof_text=kanit,
    )


@erisim("is_student_staff")
def found_item(item_id):
    return _kopru(
        web_store.found_item, "Bulundu bildiriminiz iletildi. Lütfen eşyayı Güvenlik Noktası'na teslim edin.", "user_home",
        item_id=item_id, user=g.current_user,
    )


@erisim("is_student_staff")
def create_found_report():
    form = request.form
    tarih_str = str(form.get("found_date", "")).strip()
    try:
        bulunma_tarihi = date.fromisoformat(tarih_str)
    except ValueError:
        flash("Geçerli bir bulunma tarihi giriniz.", "error")
        return redirect(url_for("user_home"))
    try:
        create_found_item_report(
            reporter=g.current_user,
            item_name=form.get("title", ""),
            category=uyarlayici.kategori_ana(form.get("category", "")),
            found_location=form.get("location", ""),
            found_date=bulunma_tarihi,
            description=form.get("description", ""),
        )
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("user_home"))
    flash("Bulunan eşya bildiriminiz Güvenlik Birimi'ne iletildi. Lütfen eşyayı Güvenlik Noktası'na teslim edin.", "success")
    return redirect(url_for("user_home"))


@erisim("is_student_staff")
def delete_user_claim(claim_id):
    guncellenen = ClaimRequest.objects.filter(
        pk=claim_id, user=g.current_user, hidden_by_user=False
    ).update(hidden_by_user=True)
    if not guncellenen:
        flash("Sahiplik talebi bulunamadı.", "error")
    else:
        flash("Sahiplik talebi listenizden kaldırıldı.", "success")
    return redirect(url_for("user_home"))


@erisim("is_student_staff")
def delete_user_found_report(report_id):
    guncellenen = FoundItemReport.objects.filter(
        pk=report_id, reporter=g.current_user, hidden_by_reporter=False
    ).update(hidden_by_reporter=True)
    if not guncellenen:
        flash("Bulunan eşya bildirimi bulunamadı.", "error")
    else:
        flash("Bulunan eşya bildirimi listenizden kaldırıldı.", "success")
    return redirect(url_for("user_home"))


@erisim("is_student_staff")
def delete_user_notification(notification_id):
    bildirim = ItemMatchNotification.objects.filter(
        pk=notification_id, recipient=g.current_user, hidden_by_recipient=False
    ).first()
    if bildirim is None:
        flash("Bildirim bulunamadı.", "error")
    else:
        bildirim.hidden_by_recipient = True
        if bildirim.read_at is None:
            bildirim.read_at = timezone.now()
        bildirim.save(update_fields=["hidden_by_recipient", "read_at"])
        flash("Bildirim listenizden kaldırıldı.", "success")
    return redirect(url_for("user_home", section="notifications"))


# ---------------------------------------------------------------------------
# Güvenlik paneli
# ---------------------------------------------------------------------------
@erisim("is_security_officer")
def admin_dashboard():
    arg = request.args
    q, kategori, konum, tarih_str, durum = (
        arg.get(a, "").strip() for a in ("q", "category", "location", "date", "status")
    )
    if len(q) > MAX_FREE_TEXT_LENGTH:
        flash(
            "Arama en fazla %d karakter olabilir." % MAX_FREE_TEXT_LENGTH,
            "error",
        )
        return redirect(url_for("admin_dashboard"))

    secili_tarih = None
    tarih_gecerli = True
    if tarih_str:
        try:
            secili_tarih = date.fromisoformat(tarih_str)
        except ValueError:
            tarih_gecerli = False

    talepler = list(web_store.list_claim_requests())
    if talepler:
        from items.models import ClaimRequest
        detaylar = {
            c.pk: c
            for c in ClaimRequest.objects.filter(pk__in=[t["id"] for t in talepler]).select_related("item")
        }
        for t in talepler:
            kayit = detaylar.get(t["id"])
            if kayit is not None:
                t["rejection_reason"] = kayit.rejection_reason
                t["item"]["status"] = kayit.item.status
                t["item"]["delivered_at"] = uyarlayici.yerel_zaman(kayit.item.delivered_at) if kayit.item.delivered_at else None
                notlar = [p for p in (kayit.item.secret_details, kayit.item.storage_code) if p]
                if notlar:
                    t["item"]["secret_note"] = " • ".join(notlar)
    kayip_ilanlari = uyarlayici.tum_kayip_ilanlari()
    bulunan_bildirimler = [
        {
            "id": r.pk,
            "title": r.item_name,
            "category": uyarlayici.kategori_sablon(r.category),
            "location": r.found_location,
            "found_date": r.found_date,
            "found_date_iso": r.found_date.isoformat(),
            "description": r.description,
            "status": r.status,
            "inventory_id": r.approved_inventory_id,
            "inventory_code": r.approved_inventory.inventory_code if r.approved_inventory_id else None,
            "storage_code": r.approved_inventory.storage_code if r.approved_inventory_id else None,
            "delivery_notification_sent": any(
                n.notification_type == NotificationType.KH09_DELIVERY
                for n in r.delivery_notifications.all()
            ),
            "created_at": uyarlayici.yerel_zaman(r.created_at),
            "reporter": {"email": r.reporter.email, "full_name": r.reporter.full_name},
        }
        for r in FoundItemReport.objects.filter(hidden_by_security=False)
        .select_related("reporter", "approved_inventory")
        .prefetch_related("delivery_notifications")
        .order_by("-created_at", "-id")
    ]
    arsiv_ay_basi, arsiv_excel_satirlari = monthly_archive_ledger_rows()
    arsiv_ay_kodu = arsiv_ay_basi.strftime("%Y-%m")
    return _sayfa(
        "admin.html",
        items=(
            uyarlayici.guvenlik_envanteri(
                q=q, category=kategori, location=konum, exact_date=secili_tarih, status=durum
            )
            if tarih_gecerli
            else []
        ),
        archived_items=uyarlayici.guvenlik_envanteri(
            status=InventoryStatus.DELIVERED, include_hidden_archive=False
        ),
        archive_excel_month=arsiv_ay_kodu,
        archive_excel_month_label=format_month_tr(arsiv_ay_kodu),
        archive_excel_rows=arsiv_excel_satirlari,
        lost_listings=kayip_ilanlari,
        claim_requests=talepler,
        pending_claims_count=sum(1 for t in talepler if t["status"] == "Beklemede"),
        found_reports=bulunan_bildirimler,
        pending_found_reports_count=sum(1 for r in bulunan_bildirimler if r["status"] == FoundItemReportStatus.PENDING),
        stats=uyarlayici.admin_istatistikleri(),
        monthly_reports=uyarlayici.admin_istatistik_raporlari(),
    )


@erisim("is_security_officer")
def update_lost_item_status(item_id):
    status = str(request.form.get("status", "")).strip()
    listing = LostItemListing.objects.filter(pk=item_id).first()
    if listing is None:
        return Response("Kayıp ilanı bulunamadı.", status=404, mimetype="text/plain")
    try:
        update_lost_listing_status(
            listing=listing,
            updated_by=g.current_user,
            status=status,
        )
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
    else:
        flash("Kayıp ilanının durumu güncellendi.", "success")
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def add_item():
    form = request.form
    veri = {
        "item_name": form.get("title", ""),
        "category": uyarlayici.kategori_ana(form.get("category", "")),
        "found_date": form.get("found_date", ""),
        "found_location": form.get("location", ""),
        "storage_code": form.get("storage_code", ""),
        "description": form.get("description", ""),
        "secret_details": form.get("secret_note", ""),
    }
    etiketler = {
        "item_name": "Eşya adı", "category": "Kategori", "found_date": "Bulunma tarihi",
        "found_location": "Bulunma yeri", "storage_code": "Dolap/raf kodu", "description": "Açıklama",
        "secret_details": "Gizli not", "photo": "Fotoğraf",
    }
    hatalar, degerler = {}, None
    try:
        degerler = validate_inventory(veri)
    except ApiValidationError as hata:
        hatalar = hata.errors
    dosyalar = _dosyalar("images")
    if len(dosyalar) > 1:  # KH-03: en çok tek fotoğraf
        hatalar.setdefault("photo", []).append("Yalnızca bir fotoğraf yükleyebilirsiniz.")
    if hatalar:
        _hatalari_goster(_mesajlar(hatalar, etiketler))
        return redirect(url_for("admin_dashboard"))
    found_report_id_raw = str(form.get("found_report_id", "")).strip()
    rapor = None
    if found_report_id_raw:
        try:
            found_report_id = int(found_report_id_raw)
        except ValueError:
            flash("Geçerli bir bulunan eşya bildirimi seçiniz.", "error")
            return redirect(url_for("admin_dashboard"))
        rapor = FoundItemReport.objects.filter(pk=found_report_id).first()
        if rapor is None:
            flash("Bulunan eşya bildirimi bulunamadı.", "error")
            return redirect(url_for("admin_dashboard"))
    try:
        foto = _yukleme(dosyalar[0]) if dosyalar else None
        if rapor is not None:
            record_inventory_for_found_report(
                report=rapor,
                recorded_by=g.current_user,
                photo=foto,
                **degerler,
            )
            flash(
                "Fiziksel teslim envanter kaydı oluşturuldu. Artık bildirimi onaylayabilirsiniz.",
                "success",
            )
        else:
            create_inventory_item(
                recorded_by=g.current_user, photo=foto, **degerler
            )
            flash("Eşya ilanı eklendi.", "success")
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def delete_item(item_id):
    return _kopru(web_store.delete_item, "İlan silindi.", "admin_dashboard", item_id=item_id, actor=g.current_user)


@erisim("is_security_officer")
def edit_item(item_id):
    form = request.form
    hatalar = []
    alanlar = {
        "item_name": _metin(
            form, "title", "Eşya adı", hatalar, MAX_FREE_TEXT_LENGTH
        ),
        "category": _kategori(form, hatalar),
        "found_location": _metin(
            form, "location", "Bulunma yeri", hatalar, MAX_FREE_TEXT_LENGTH
        ),
        "status": normalize_choice_value(form.get("status", ""), InventoryStatus.choices),
        "secret_details": str(form.get("secret_note", "")).strip(),
    }
    if alanlar["status"] not in InventoryStatus.values:
        hatalar.append("Geçerli bir durum seçiniz.")
    if hatalar:
        _hatalari_goster(hatalar)
        return redirect(url_for("admin_dashboard"))
    dosyalar = [_yukleme(d) for d in _dosyalar("new_images")]
    return _kopru(
        web_store.edit_item, "İlan güncellendi.", "admin_dashboard",
        item_id=item_id, actor=g.current_user, fields=alanlar, new_images=dosyalar,
        remove_image=form.get("remove_image") == "1",
    )


@erisim("is_security_officer")
def approve_claim(claim_id):
    return _kopru(web_store.approve_claim, "Talep onaylandı.", "admin_dashboard", claim_id=claim_id, actor=g.current_user)


@erisim("is_security_officer")
def reject_claim(claim_id):
    try:
        gerekce = validate_claim_rejection_reason(
            request.form.get("rejection_reason", ""), required=False
        )
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("admin_dashboard"))
    kwargs = {"claim_id": claim_id, "actor": g.current_user}
    if gerekce:
        kwargs["rejection_reason"] = gerekce
    return _kopru(web_store.reject_claim, "Talep reddedildi.", "admin_dashboard", **kwargs)


@erisim("is_security_officer")
def deliver_claim(claim_id):
    return _kopru(
        web_store.deliver_claim,
        "Eşya onaylı kişiye teslim edildi ve arşive alındı.",
        "admin_dashboard",
        claim_id=claim_id,
        actor=g.current_user,
    )


@erisim("is_security_officer")
def delete_claim(claim_id):
    guncellenen = ClaimRequest.objects.filter(
        pk=claim_id, hidden_by_security=False
    ).update(hidden_by_security=True)
    if not guncellenen:
        flash("Talep bulunamadı.", "error")
    else:
        flash("Talep listeden kaldırıldı.", "success")
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def delete_found_report(report_id):
    guncellenen = FoundItemReport.objects.filter(
        pk=report_id, hidden_by_security=False
    ).update(hidden_by_security=True)
    if not guncellenen:
        flash("Bulunan eşya bildirimi bulunamadı.", "error")
    else:
        flash("Bulunan eşya bildirimi listeden kaldırıldı.", "success")
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def delete_archived_item(item_id):
    guncellenen = FoundItemInventory.objects.filter(
        pk=item_id, status=InventoryStatus.DELIVERED, hidden_from_archive=False
    ).update(hidden_from_archive=True)
    if not guncellenen:
        flash("Arşiv kaydı bulunamadı.", "error")
    else:
        flash("Arşiv kaydı listeden kaldırıldı.", "success")
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def send_found_report_notification(report_id):
    rapor = FoundItemReport.objects.select_related("reporter").filter(pk=report_id).first()
    if rapor is None:
        flash("Bulunan eşya bildirimi bulunamadı.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        _, created = send_found_report_delivery_notification(
            report=rapor, actor=g.current_user
        )
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("admin_dashboard"))
    if created:
        flash("Kullanıcıya teslim bildirimi gönderildi.", "success")
    else:
        flash("Bu bildirim için kullanıcıya zaten teslim bildirimi gönderildi.", "error")
    return redirect(url_for("admin_dashboard"))


@erisim("is_security_officer")
def approve_found_report(report_id):
    rapor = FoundItemReport.objects.select_related("approved_inventory").filter(pk=report_id).first()
    if rapor is None:
        flash("Bulunan eşya bildirimi bulunamadı.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        approve_found_item_report(report=rapor, approved_by=g.current_user)
    except ValidationError as hata:
        _hatalari_goster(hata.messages)
        return redirect(url_for("admin_dashboard"))
    flash("Bulunan eşya bildirimi onaylandı ve bulunan eşyalar listesinde yayınlandı.", "success")
    return redirect(url_for("admin_dashboard"))


# ---------------------------------------------------------------------------
# Kayıt
# ---------------------------------------------------------------------------
# (yol, uç adı, görünüm, yöntemler): yollar ve uç adları orhan v2/onizleme.py ile birebir aynıdır.
# Şablon JS'ine gömülü 4 yol: /panel/items/<id>/edit/, /my-items/<id>/edit/, /items/<id>/claim/, /items/<id>/found/
WEB_KURALLARI = (
    ("/", "index", index, ("GET",)),
    ("/login", "login", login, ("POST",)),
    ("/register", "register", register, ("POST",)),
    ("/logout", "logout", logout, ("POST",)),
    ("/home", "user_home", user_home, ("GET",)),
    ("/admin", "admin_dashboard", admin_dashboard, ("GET",)),
    ("/panel/lost-items/<int:item_id>/status/", "update_lost_item_status", update_lost_item_status, ("POST",)),
    ("/panel/items/add/", "add_item", add_item, ("POST",)),
    ("/panel/items/<int:item_id>/delete/", "delete_item", delete_item, ("POST",)),
    ("/panel/items/<int:item_id>/edit/", "edit_item", edit_item, ("POST",)),
    ("/panel/claims/<int:claim_id>/approve/", "approve_claim", approve_claim, ("POST",)),
    ("/panel/claims/<int:claim_id>/reject/", "reject_claim", reject_claim, ("POST",)),
    ("/panel/claims/<int:claim_id>/deliver/", "deliver_claim", deliver_claim, ("POST",)),
    ("/panel/claims/<int:claim_id>/delete/", "delete_claim", delete_claim, ("POST",)),
    ("/panel/found-reports/<int:report_id>/notify/", "send_found_report_notification", send_found_report_notification, ("POST",)),
    ("/panel/found-reports/<int:report_id>/approve/", "approve_found_report", approve_found_report, ("POST",)),
    ("/panel/found-reports/<int:report_id>/delete/", "delete_found_report", delete_found_report, ("POST",)),
    ("/panel/archive/<int:item_id>/delete/", "delete_archived_item", delete_archived_item, ("POST",)),
    ("/my-items/create/", "create_lost_report", create_lost_report, ("POST",)),
    ("/my-items/<int:item_id>/delete/", "delete_user_item", delete_user_item, ("POST",)),
    ("/my-items/<int:item_id>/edit/", "edit_user_item", edit_user_item, ("POST",)),
    ("/my-claims/<int:claim_id>/delete/", "delete_user_claim", delete_user_claim, ("POST",)),
    ("/items/<int:item_id>/claim/", "claim_item", claim_item, ("POST",)),
    ("/items/<int:item_id>/found/", "found_item", found_item, ("POST",)),
    ("/found-reports/create/", "create_found_report", create_found_report, ("POST",)),
    ("/found-reports/<int:report_id>/delete/", "delete_user_found_report", delete_user_found_report, ("POST",)),
    ("/notifications/<int:notification_id>/delete/", "delete_user_notification", delete_user_notification, ("POST",)),
)


def register_web(app):
    """Şablon filtrelerini/global'lerini ve HTML rotalarını doğrudan uygulamaya kaydeder."""
    app.add_template_filter(tarih, "tarih")
    app.add_template_filter(tarih_saat, "tarih_saat")
    app.add_template_filter(js_kacis, "js_kacis")
    app.add_template_global(csrf_token, "csrf_token")
    for yol, uc, gorunum, yontemler in WEB_KURALLARI:
        app.add_url_rule(yol, endpoint=uc, view_func=gorunum, methods=list(yontemler))
