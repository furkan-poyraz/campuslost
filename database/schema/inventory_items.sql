-- inventory_items: Güvenlik Görevlisinin fiziksel olarak teslim aldığı eşyanın kaydı; arama, talep ve teslimin merkezidir.
-- Dayanak: KH-03, KH-04, KH-07, KH-11.
CREATE TABLE inventory_items (
    id INTEGER NOT NULL PRIMARY KEY,
    core_item_name TEXT NOT NULL
        CONSTRAINT ck_inventory_items_core_item_name_length CHECK (LENGTH(core_item_name) <= 140),
    core_category TEXT NOT NULL
        CONSTRAINT ck_inventory_items_core_category_length CHECK (LENGTH(core_category) <= 50),
    core_found_location TEXT NOT NULL
        CONSTRAINT ck_inventory_items_core_found_location_length CHECK (LENGTH(core_found_location) <= 140),
    core_found_date TEXT NOT NULL
        CONSTRAINT ck_inventory_items_core_found_date_date_format CHECK (core_found_date IS date(core_found_date)),
    storage_code TEXT NOT NULL
        CONSTRAINT ck_inventory_items_storage_code_length CHECK (LENGTH(storage_code) <= 50),
    core_description TEXT NOT NULL
        CONSTRAINT ck_inventory_items_core_description_length CHECK (LENGTH(core_description) <= 140),
    secret_details TEXT
        CONSTRAINT ck_inventory_items_secret_details_optional_text CHECK (secret_details IS NULL OR (LENGTH(TRIM(secret_details)) > 0 AND LENGTH(secret_details) <= 140)),
    photo_path TEXT
        CONSTRAINT ck_inventory_items_photo_path_optional_text CHECK (photo_path IS NULL OR (LENGTH(TRIM(photo_path)) > 0 AND LENGTH(photo_path) <= 100)),
    status TEXT NOT NULL DEFAULT 'Beklemede'
        CONSTRAINT ck_inventory_items_status_values CHECK (status IN ('Beklemede', 'İnceleniyor', 'Teslim Edildi')),
    delivered_at TEXT
        CONSTRAINT ck_inventory_items_delivered_at_datetime_format CHECK (delivered_at IS datetime(delivered_at) AND substr(delivered_at, 12, 2) < '24'),
    recorded_by_id INTEGER NOT NULL
        REFERENCES users (id) ON DELETE RESTRICT,
    core_created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        CONSTRAINT ck_inventory_items_core_created_at_datetime_format CHECK (core_created_at IS datetime(core_created_at) AND substr(core_created_at, 12, 2) < '24')
) STRICT;

CREATE INDEX idx_inventory_items_recorded_by_id ON inventory_items (recorded_by_id);
CREATE INDEX idx_inventory_items_core_category ON inventory_items (core_category);
CREATE INDEX idx_inventory_items_core_found_date ON inventory_items (core_found_date);
CREATE INDEX idx_inventory_items_core_found_location ON inventory_items (core_found_location);
CREATE INDEX idx_inventory_items_status ON inventory_items (status);
