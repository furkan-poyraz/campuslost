-- match_notifications: a private suggestion linking a lost listing to found stock.
CREATE TABLE match_notifications (
    id INTEGER NOT NULL PRIMARY KEY,
    recipient_id INTEGER NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
    lost_listing_id INTEGER NOT NULL REFERENCES lost_listings (id) ON DELETE RESTRICT,
    found_item_id INTEGER NOT NULL REFERENCES inventory_items (id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        CONSTRAINT ck_match_notifications_created_at_datetime_format CHECK (
            created_at IS datetime(created_at) AND substr(created_at, 12, 2) < '24'
        ),
    read_at TEXT
        CONSTRAINT ck_match_notifications_read_at_datetime_format CHECK (
            read_at IS NULL OR (read_at IS datetime(read_at) AND substr(read_at, 12, 2) < '24')
        ),
    CONSTRAINT uq_match_notifications_lost_found UNIQUE (lost_listing_id, found_item_id)
) STRICT;

CREATE INDEX idx_match_notifications_recipient_read_created
    ON match_notifications (recipient_id, read_at, created_at);
