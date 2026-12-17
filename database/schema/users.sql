-- users: Sisteme giriş yapan kişi (Öğrenci/Personel ya da Güvenlik Görevlisi); rol tek sütundadır, rol/izin tablosu yoktur.
-- Dayanak: KH-01.
CREATE TABLE users (
    id INTEGER NOT NULL PRIMARY KEY,
    email TEXT NOT NULL COLLATE NOCASE
        CONSTRAINT uq_users_email UNIQUE
        CONSTRAINT ck_users_email_length CHECK (LENGTH(email) <= 254)
        CONSTRAINT ck_users_email_lowercase CHECK (email COLLATE BINARY = lower(email)),
    password_hash TEXT NOT NULL
        CONSTRAINT ck_users_password_hash_length CHECK (LENGTH(password_hash) <= 128),
    full_name TEXT NOT NULL
        CONSTRAINT ck_users_full_name_length CHECK (LENGTH(full_name) <= 140),
    role TEXT NOT NULL DEFAULT 'Öğrenci/Personel'
        CONSTRAINT ck_users_role_values CHECK (role IN ('Öğrenci/Personel', 'Güvenlik Görevlisi'))
) STRICT;
