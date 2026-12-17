-- lost_listing_photos: Kayıp ilanına eklenen isteğe bağlı fotoğraflar (ilan başına en çok 5); dosya diskte, tabloda yalnızca yol durur.
-- Dayanak: ekip kararı (KH-02 bağlamı).
CREATE TABLE lost_listing_photos (
    id INTEGER NOT NULL PRIMARY KEY,
    core_listing_id INTEGER NOT NULL
        REFERENCES lost_listings (id) ON DELETE RESTRICT,
    photo_path TEXT NOT NULL
        CONSTRAINT ck_lost_listing_photos_photo_path_length CHECK (LENGTH(photo_path) <= 100)
) STRICT;

CREATE INDEX idx_lost_listing_photos_core_listing_id ON lost_listing_photos (core_listing_id);
