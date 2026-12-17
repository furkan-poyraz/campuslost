-- lost_listing_finders: "Bu eşyayı ben buldum" bildirimi (hangi ilan için, kimin, ne zaman); bildirim ilanı "Bulundu" yapar.
-- Dayanak: ekip kararı (KH-08 bağlamı).
CREATE TABLE lost_listing_finders (
    id INTEGER NOT NULL PRIMARY KEY,
    core_listing_id INTEGER NOT NULL
        REFERENCES lost_listings (id) ON DELETE RESTRICT,
    finder_id INTEGER NOT NULL
        REFERENCES users (id) ON DELETE RESTRICT,
    core_created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        CONSTRAINT ck_lost_listing_finders_core_created_at_datetime_format CHECK (core_created_at IS datetime(core_created_at) AND substr(core_created_at, 12, 2) < '24'),
    CONSTRAINT uq_lost_listing_finders_listing_finder UNIQUE (core_listing_id, finder_id)
) STRICT;

CREATE INDEX idx_lost_listing_finders_finder_id ON lost_listing_finders (finder_id);
