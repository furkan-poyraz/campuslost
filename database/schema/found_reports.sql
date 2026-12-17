-- found_reports: Öğrenci/Personelin bulduğu eşya bildirimi; Güvenlik Görevlisi onayına düşer, onaylanana kadar herkese açık listede görünmez.
-- Dayanak: KH-09.
CREATE TABLE found_reports (
    id INTEGER NOT NULL PRIMARY KEY,
    reporter_id INTEGER NOT NULL
        REFERENCES users (id) ON DELETE RESTRICT,
    core_item_name TEXT NOT NULL
        CONSTRAINT ck_found_reports_core_item_name_length CHECK (LENGTH(core_item_name) <= 140),
    core_category TEXT NOT NULL
        CONSTRAINT ck_found_reports_core_category_length CHECK (LENGTH(core_category) <= 50),
    core_found_location TEXT NOT NULL
        CONSTRAINT ck_found_reports_core_found_location_length CHECK (LENGTH(core_found_location) <= 140),
    core_found_date TEXT NOT NULL
        CONSTRAINT ck_found_reports_core_found_date_date_format CHECK (core_found_date IS date(core_found_date)),
    core_description TEXT NOT NULL
        CONSTRAINT ck_found_reports_core_description_length CHECK (LENGTH(core_description) <= 140),
    status TEXT NOT NULL DEFAULT 'Beklemede'
        CONSTRAINT ck_found_reports_status_length CHECK (LENGTH(status) <= 30),
    approved_inventory_id INTEGER
        REFERENCES inventory_items (id) ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_found_reports_reporter_id ON found_reports (reporter_id);
CREATE INDEX idx_found_reports_approved_inventory_id ON found_reports (approved_inventory_id);
