-- ownership_claims: Ayırt edici bilgiyle açılan sahiplik talebi ve Güvenlik Görevlisinin kararı (onay ya da gerekçeli ret).
-- Dayanak: KH-05, KH-06, KH-07, KH-10.
CREATE TABLE ownership_claims (
    id INTEGER NOT NULL PRIMARY KEY,
    item_id INTEGER NOT NULL
        REFERENCES inventory_items (id) ON DELETE RESTRICT,
    user_id INTEGER NOT NULL
        REFERENCES users (id) ON DELETE RESTRICT,
    proof_text TEXT NOT NULL
        CONSTRAINT ck_ownership_claims_proof_text_length_20_140 CHECK (LENGTH(TRIM(proof_text)) >= 20 AND LENGTH(proof_text) <= 140),
    status TEXT NOT NULL DEFAULT 'Beklemede'
        CONSTRAINT ck_ownership_claims_status_values CHECK (status IN ('Beklemede', 'Onaylandı', 'Reddedildi')),
    rejection_reason TEXT
        CONSTRAINT ck_ownership_claims_rejection_reason_optional_text CHECK (rejection_reason IS NULL OR (LENGTH(TRIM(rejection_reason)) > 0 AND LENGTH(rejection_reason) <= 140))
        CONSTRAINT ck_ownership_claims_rejection_reason_required_if_rejected CHECK (status <> 'Reddedildi' OR rejection_reason IS NOT NULL),
    decided_by_id INTEGER
        REFERENCES users (id) ON DELETE RESTRICT,
    decided_at TEXT
        CONSTRAINT ck_ownership_claims_decided_at_datetime_format CHECK (decided_at IS datetime(decided_at) AND substr(decided_at, 12, 2) < '24')
) STRICT;

CREATE UNIQUE INDEX uq_ownership_claims_active_per_user_item ON ownership_claims (item_id, user_id)
    WHERE status IN ('Beklemede', 'Onaylandı');
CREATE UNIQUE INDEX uq_ownership_claims_one_approved_per_item ON ownership_claims (item_id)
    WHERE status = 'Onaylandı';
CREATE INDEX idx_ownership_claims_item_id ON ownership_claims (item_id);
CREATE INDEX idx_ownership_claims_user_id ON ownership_claims (user_id);
CREATE INDEX idx_ownership_claims_decided_by_id ON ownership_claims (decided_by_id);
