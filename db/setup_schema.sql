CREATE TABLE IF NOT EXISTS warehouse_settings (
    setting_id INTEGER PRIMARY KEY CHECK (setting_id = 1),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0)
) STRICT;

CREATE TABLE IF NOT EXISTS cell_setup_draft (
    draft_id INTEGER PRIMARY KEY AUTOINCREMENT,
    label_code TEXT NOT NULL CHECK (length(label_code) > 0),
    zone TEXT NOT NULL CHECK (length(zone) > 0),
    rack TEXT NOT NULL CHECK (length(rack) > 0),
    tier INTEGER NOT NULL CHECK (tier > 0),
    position INTEGER NOT NULL CHECK (position > 0)
) STRICT;

-- Opening balances are a receipt subtype and keep the same original-receipt foreign key.
CREATE TABLE IF NOT EXISTS opening_balance (
    document_id INTEGER PRIMARY KEY,
    source_type TEXT GENERATED ALWAYS AS ('receipt') VIRTUAL,
    FOREIGN KEY (document_id, source_type)
        REFERENCES warehouse_document (document_id, document_type) ON DELETE RESTRICT
) STRICT;

CREATE TRIGGER IF NOT EXISTS opening_balance_requires_draft
BEFORE INSERT ON opening_balance
WHEN EXISTS (SELECT 1 FROM warehouse_document WHERE document_id = NEW.document_id AND status <> 'draft')
BEGIN
    SELECT RAISE(ABORT, 'opening_balance_requires_draft');
END;

CREATE TRIGGER IF NOT EXISTS keep_opening_balance_type
BEFORE DELETE ON opening_balance
WHEN EXISTS (SELECT 1 FROM warehouse_document WHERE document_id = OLD.document_id AND status = 'posted')
BEGIN
    SELECT RAISE(ABORT, 'posted_opening_balance_is_immutable');
END;

CREATE TRIGGER IF NOT EXISTS keep_opening_balance_document
BEFORE UPDATE ON opening_balance
BEGIN
    SELECT RAISE(ABORT, 'opening_balance_document_is_immutable');
END;
