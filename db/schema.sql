CREATE TABLE depositor (
    depositor_id INTEGER PRIMARY KEY CHECK (depositor_id BETWEEN 1 AND 2147483647),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0)
) STRICT;

CREATE TABLE contract (
    contract_id INTEGER PRIMARY KEY CHECK (contract_id BETWEEN 1 AND 2147483647),
    depositor_id INTEGER NOT NULL REFERENCES depositor ON DELETE RESTRICT,
    contract_number TEXT NOT NULL CHECK (length(trim(contract_number)) > 0),
    contract_date TEXT NOT NULL CHECK (
        date(contract_date, '+0 days') IS contract_date AND substr(contract_date, 1, 4) <> '0000'
    ),
    UNIQUE (depositor_id, contract_number)
) STRICT;

CREATE TABLE product (
    sku TEXT PRIMARY KEY CHECK (length(trim(sku)) > 0),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    unit_code TEXT NOT NULL DEFAULT 'PCS' CHECK (unit_code = 'PCS')
) STRICT;

CREATE TABLE storage_cell (
    cell_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (cell_id BETWEEN 1 AND 2147483647),
    label_code TEXT NOT NULL UNIQUE CHECK (length(label_code) > 0 AND label_code = trim(label_code)),
    zone TEXT NOT NULL CHECK (length(zone) > 0 AND zone = trim(zone)),
    rack TEXT NOT NULL CHECK (length(rack) > 0 AND rack = trim(rack)),
    tier INTEGER NOT NULL CHECK (tier > 0),
    position INTEGER NOT NULL CHECK (position > 0),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'archived')),
    UNIQUE (zone, rack, tier, position)
) STRICT;

CREATE TABLE release_request (
    request_id INTEGER PRIMARY KEY CHECK (request_id > 0),
    request_number TEXT NOT NULL CHECK (length(trim(request_number)) > 0),
    contract_id INTEGER NOT NULL REFERENCES contract ON DELETE RESTRICT,
    sku TEXT NOT NULL REFERENCES product,
    quantity_units INTEGER NOT NULL CHECK (quantity_units BETWEEN 1 AND 2147483647),
    recipient_reference TEXT NOT NULL CHECK (length(trim(recipient_reference)) > 0),
    registered_at TEXT NOT NULL CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', registered_at, '+0 seconds') IS registered_at
        AND substr(registered_at, 1, 4) <> '0000'
    ),
    workflow_status TEXT NOT NULL DEFAULT 'open' CHECK (workflow_status IN ('open', 'needs_review', 'cancelled')),
    UNIQUE (contract_id, request_number)
) STRICT;

CREATE TABLE warehouse_document (
    document_id INTEGER PRIMARY KEY CHECK (document_id > 0),
    document_number TEXT NOT NULL CHECK (length(trim(document_number)) > 0),
    document_type TEXT NOT NULL CHECK (document_type IN ('receipt', 'transfer', 'issue')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'needs_review', 'posted', 'cancelled')),
    created_at TEXT NOT NULL CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', created_at, '+0 seconds') IS created_at
        AND substr(created_at, 1, 4) <> '0000'
    ),
    posted_at TEXT CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', posted_at, '+0 seconds') IS posted_at
        AND substr(posted_at, 1, 4) <> '0000'
    ),
    request_id INTEGER UNIQUE REFERENCES release_request ON DELETE RESTRICT,
    recipient_verified_at TEXT CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', recipient_verified_at, '+0 seconds') IS recipient_verified_at
        AND substr(recipient_verified_at, 1, 4) <> '0000'
    ),
    CHECK ((status = 'posted') = (posted_at IS NOT NULL)),
    CHECK ((document_type = 'issue') = (request_id IS NOT NULL)),
    CHECK (document_type = 'issue' OR recipient_verified_at IS NULL),
    CHECK (document_type <> 'issue' OR status <> 'posted' OR recipient_verified_at IS NOT NULL),
    CHECK (posted_at >= created_at AND (recipient_verified_at IS NULL OR recipient_verified_at <= posted_at)),
    UNIQUE (document_type, document_number),
    UNIQUE (document_id, document_type)
) STRICT;

CREATE TABLE lot (
    lot_id INTEGER PRIMARY KEY CHECK (lot_id BETWEEN 1 AND 2147483647),
    lot_code TEXT NOT NULL UNIQUE CHECK (length(trim(lot_code)) > 0),
    contract_id INTEGER NOT NULL REFERENCES contract ON DELETE RESTRICT,
    sku TEXT NOT NULL REFERENCES product,
    receipt_document_id INTEGER NOT NULL,
    receipt_type TEXT GENERATED ALWAYS AS ('receipt') VIRTUAL,
    received_at TEXT NOT NULL CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', received_at, '+0 seconds') IS received_at
        AND substr(received_at, 1, 4) <> '0000'
    ),
    receipt_expected_units INTEGER NOT NULL CHECK (receipt_expected_units BETWEEN 1 AND 2147483647),
    inspection_status TEXT NOT NULL CHECK (inspection_status IN ('accepted', 'needs_review')),
    condition_note TEXT,
    CHECK (inspection_status <> 'needs_review' OR length(trim(coalesce(condition_note, ''))) > 0),
    FOREIGN KEY (receipt_document_id, receipt_type)
        REFERENCES warehouse_document (document_id, document_type) ON DELETE RESTRICT
) STRICT;

CREATE TABLE stock_movement (
    movement_id INTEGER PRIMARY KEY CHECK (movement_id > 0),
    document_id INTEGER NOT NULL REFERENCES warehouse_document ON DELETE RESTRICT,
    lot_id INTEGER NOT NULL REFERENCES lot ON DELETE RESTRICT,
    cell_id INTEGER NOT NULL REFERENCES storage_cell ON DELETE RESTRICT,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    quantity_units INTEGER NOT NULL CHECK (quantity_units BETWEEN 1 AND 2147483647),
    UNIQUE (document_id, lot_id, cell_id, direction)
) STRICT;

CREATE TABLE discrepancy (
    discrepancy_id INTEGER PRIMARY KEY CHECK (discrepancy_id > 0),
    check_type TEXT NOT NULL CHECK (check_type IN ('receipt', 'picking', 'stock_check')),
    lot_id INTEGER NOT NULL REFERENCES lot,
    cell_id INTEGER REFERENCES storage_cell,
    request_id INTEGER REFERENCES release_request,
    reference_quantity_units INTEGER CHECK (reference_quantity_units BETWEEN 0 AND 2147483647),
    observed_quantity_units INTEGER NOT NULL CHECK (observed_quantity_units BETWEEN 0 AND 2147483647),
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    recorded_at TEXT NOT NULL CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', recorded_at, '+0 seconds') IS recorded_at
        AND substr(recorded_at, 1, 4) <> '0000'
    ),
    resolved_at TEXT CHECK (
        strftime('%Y-%m-%dT%H:%M:%SZ', resolved_at, '+0 seconds') IS resolved_at
        AND substr(resolved_at, 1, 4) <> '0000'
    ),
    CHECK ((check_type = 'picking') = (request_id IS NOT NULL)),
    CHECK ((check_type = 'receipt') = (reference_quantity_units IS NULL)),
    CHECK (check_type = 'receipt' OR cell_id IS NOT NULL),
    CHECK (resolved_at >= recorded_at)
) STRICT;

-- The contract number key already supports lookup by depositor_id.
CREATE INDEX lot_by_contract_and_sku ON lot (contract_id, sku, received_at);
CREATE INDEX lot_by_sku ON lot (sku);
CREATE INDEX lot_by_receipt ON lot (receipt_document_id);
CREATE INDEX movement_by_lot_and_cell ON stock_movement (lot_id, cell_id, document_id);
CREATE INDEX movement_by_cell ON stock_movement (cell_id, lot_id);
CREATE INDEX active_storage_cells ON storage_cell (cell_id) WHERE status = 'active';
CREATE INDEX discrepancy_by_request ON discrepancy (request_id);

CREATE VIEW stock_balance AS
SELECT m.lot_id, m.cell_id,
       sum(CASE m.direction WHEN 'in' THEN m.quantity_units ELSE -m.quantity_units END) AS quantity_units
FROM stock_movement AS m
JOIN warehouse_document AS d USING (document_id)
WHERE d.status = 'posted'
GROUP BY m.lot_id, m.cell_id
HAVING sum(CASE m.direction WHEN 'in' THEN m.quantity_units ELSE -m.quantity_units END) <> 0;

CREATE VIEW stock_detail AS
SELECT c.depositor_id, c.contract_id, c.contract_number, l.sku, l.lot_id, l.lot_code,
       s.cell_id, s.label_code, s.status AS cell_status, l.received_at, l.inspection_status,
       b.quantity_units
FROM stock_balance AS b
JOIN lot AS l USING (lot_id)
JOIN contract AS c USING (contract_id)
JOIN storage_cell AS s USING (cell_id);

CREATE TRIGGER insert_document_as_draft
BEFORE INSERT ON warehouse_document WHEN NEW.status = 'posted'
BEGIN
    SELECT RAISE(ABORT, 'posted_requires_draft');
END;

CREATE TRIGGER keep_posted_document
BEFORE UPDATE ON warehouse_document WHEN OLD.status = 'posted'
BEGIN
    SELECT RAISE(ABORT, 'posted_document_is_immutable');
END;

CREATE TRIGGER keep_posted_movements_on_insert
BEFORE INSERT ON stock_movement
WHEN EXISTS (SELECT 1 FROM warehouse_document WHERE document_id = NEW.document_id AND status = 'posted')
BEGIN
    SELECT RAISE(ABORT, 'posted_movements_are_immutable');
END;

CREATE TRIGGER keep_posted_movements_on_update
BEFORE UPDATE ON stock_movement
WHEN EXISTS (
    SELECT 1 FROM warehouse_document
    WHERE document_id IN (OLD.document_id, NEW.document_id) AND status = 'posted'
)
BEGIN
    SELECT RAISE(ABORT, 'posted_movements_are_immutable');
END;

CREATE TRIGGER keep_posted_movements_on_delete
BEFORE DELETE ON stock_movement
WHEN EXISTS (SELECT 1 FROM warehouse_document WHERE document_id = OLD.document_id AND status = 'posted')
BEGIN
    SELECT RAISE(ABORT, 'posted_movements_are_immutable');
END;

CREATE TRIGGER keep_posted_lot
BEFORE UPDATE ON lot
WHEN EXISTS (
    SELECT 1 FROM warehouse_document
    WHERE document_id IN (OLD.receipt_document_id, NEW.receipt_document_id) AND status = 'posted'
)
BEGIN
    SELECT RAISE(ABORT, 'posted_lot_is_immutable');
END;

CREATE TRIGGER lot_requires_unposted_receipt
BEFORE INSERT ON lot
WHEN EXISTS (
    SELECT 1 FROM warehouse_document WHERE document_id = NEW.receipt_document_id AND status = 'posted'
)
BEGIN
    SELECT RAISE(ABORT, 'posted_lot_is_immutable');
END;

CREATE TRIGGER keep_posted_request
BEFORE UPDATE ON release_request
WHEN EXISTS (SELECT 1 FROM warehouse_document WHERE request_id = OLD.request_id AND status = 'posted')
BEGIN
    SELECT RAISE(ABORT, 'issued_request_is_immutable');
END;

CREATE TRIGGER keep_contract_depositor
BEFORE UPDATE OF depositor_id ON contract
WHEN NEW.depositor_id <> OLD.depositor_id AND (
    EXISTS (SELECT 1 FROM lot WHERE contract_id = OLD.contract_id)
    OR EXISTS (SELECT 1 FROM release_request WHERE contract_id = OLD.contract_id)
)
BEGIN
    SELECT RAISE(ABORT, 'referenced_contract_depositor_is_immutable');
END;

CREATE TRIGGER keep_used_cell_address
BEFORE UPDATE OF cell_id, label_code, zone, rack, tier, position ON storage_cell
WHEN (NEW.cell_id, NEW.label_code, NEW.zone, NEW.rack, NEW.tier, NEW.position)
     <> (OLD.cell_id, OLD.label_code, OLD.zone, OLD.rack, OLD.tier, OLD.position)
    AND EXISTS (SELECT 1 FROM stock_movement WHERE cell_id = OLD.cell_id)
BEGIN
    SELECT RAISE(ABORT, 'used_cell_address_is_immutable');
END;

CREATE TRIGGER keep_stock_in_active_cells
BEFORE UPDATE OF status ON storage_cell
WHEN NEW.status <> 'active' AND EXISTS (SELECT 1 FROM stock_balance WHERE cell_id = OLD.cell_id)
BEGIN
    SELECT RAISE(ABORT, 'cell_has_stock');
END;

-- Posting makes staged movements visible to stock_balance in the same write.
CREATE TRIGGER validate_warehouse_posting
BEFORE UPDATE OF status ON warehouse_document WHEN NEW.status = 'posted' AND OLD.status <> 'posted'
BEGIN
    SELECT RAISE(ABORT, 'posted_requires_draft') WHERE OLD.status <> 'draft';

    SELECT RAISE(ABORT, 'document_has_no_movements')
    WHERE NOT EXISTS (SELECT 1 FROM stock_movement WHERE document_id = NEW.document_id);

    SELECT RAISE(ABORT, 'movement_requires_active_cell_and_accepted_lot')
    WHERE EXISTS (
        SELECT 1 FROM stock_movement AS m
        JOIN storage_cell AS s USING (cell_id)
        JOIN lot AS l USING (lot_id)
        JOIN warehouse_document AS receipt ON receipt.document_id = l.receipt_document_id
        WHERE m.document_id = NEW.document_id
          AND (s.status <> 'active' OR l.inspection_status <> 'accepted'
               OR (NEW.document_type <> 'receipt' AND receipt.status <> 'posted'))
    );

    SELECT RAISE(ABORT, 'invalid_receipt_movements')
    WHERE NEW.document_type = 'receipt' AND (
        EXISTS (
            SELECT 1 FROM stock_movement AS m JOIN lot AS l USING (lot_id)
            WHERE m.document_id = NEW.document_id
              AND (m.direction <> 'in' OR l.receipt_document_id <> NEW.document_id)
        ) OR (
            SELECT count(DISTINCT l.contract_id) FROM stock_movement AS m JOIN lot AS l USING (lot_id)
            WHERE m.document_id = NEW.document_id
        ) <> 1 OR EXISTS (
            SELECT 1 FROM stock_movement WHERE document_id = NEW.document_id
            GROUP BY lot_id HAVING sum(quantity_units) > 2147483647
        )
    );

    SELECT RAISE(ABORT, 'unbalanced_transfer')
    WHERE NEW.document_type = 'transfer' AND (
        (SELECT count(*) FROM stock_movement WHERE document_id = NEW.document_id) <> 2
        OR NOT EXISTS (
            SELECT 1 FROM stock_movement AS outgoing
            JOIN stock_movement AS incoming USING (document_id, lot_id, quantity_units)
            WHERE outgoing.document_id = NEW.document_id AND outgoing.direction = 'out'
              AND incoming.direction = 'in' AND outgoing.cell_id <> incoming.cell_id
        )
    );

    -- A contract has exactly one depositor. Equal contract IDs establish ownership.
    SELECT RAISE(ABORT, 'issue_movement_does_not_match_request')
    WHERE NEW.document_type = 'issue' AND EXISTS (
        SELECT 1 FROM stock_movement AS m
        JOIN lot AS l USING (lot_id)
        JOIN release_request AS r ON r.request_id = NEW.request_id
        WHERE m.document_id = NEW.document_id
          AND (m.direction <> 'out' OR l.contract_id <> r.contract_id OR l.sku <> r.sku)
    );

    SELECT RAISE(ABORT, 'issue_requires_open_request_and_full_quantity')
    WHERE NEW.document_type = 'issue' AND NOT EXISTS (
        SELECT 1 FROM release_request AS r
        WHERE r.request_id = NEW.request_id AND r.workflow_status = 'open' AND r.quantity_units = (
            SELECT sum(quantity_units) FROM stock_movement WHERE document_id = NEW.document_id
        )
    );

    SELECT RAISE(ABORT, 'insufficient_stock_in_cell')
    WHERE EXISTS (
        SELECT 1 FROM stock_movement AS m
        WHERE m.document_id = NEW.document_id AND m.direction = 'out' AND m.quantity_units > coalesce((
            SELECT b.quantity_units FROM stock_balance AS b WHERE b.lot_id = m.lot_id AND b.cell_id = m.cell_id
        ), 0)
    );
END;
