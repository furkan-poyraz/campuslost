-- lost_listings: Öğrenci/Personelin kaybettiği eşya için açtığı ilan; yalnızca sahibi düzenler ve "Bulundu" olarak kapatır.
-- Dayanak: KH-02, KH-08.
CREATE TABLE lost_listings (
    id INTEGER NOT NULL PRIMARY KEY,
    owner_id INTEGER NOT NULL
        REFERENCES users (id) ON DELETE RESTRICT,
    core_item_name TEXT NOT NULL
        CONSTRAINT ck_lost_listings_core_item_name_length CHECK (LENGTH(core_item_name) <= 140),
    core_category TEXT NOT NULL
        CONSTRAINT ck_lost_listings_core_category_length CHECK (LENGTH(core_category) <= 50),
    lost_date TEXT NOT NULL
        CONSTRAINT ck_lost_listings_lost_date_date_format CHECK (lost_date IS date(lost_date)),
    estimated_location TEXT NOT NULL
        CONSTRAINT ck_lost_listings_estimated_location_length CHECK (LENGTH(estimated_location) <= 140),
    core_description TEXT NOT NULL
        CONSTRAINT ck_lost_listings_core_description_length CHECK (LENGTH(core_description) <= 140),
    status TEXT NOT NULL DEFAULT 'Aktif İlan'
        CONSTRAINT ck_lost_listings_status_length CHECK (LENGTH(status) <= 30)
) STRICT;

CREATE INDEX idx_lost_listings_owner_id ON lost_listings (owner_id);
