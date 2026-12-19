INSERT INTO depositor (depositor_id, name) VALUES (1, 'Поклажедатель А'), (2, 'Поклажедатель Б');
INSERT INTO contract (contract_id, depositor_id, contract_number, contract_date) VALUES
    (101, 1, 'А-01', '2026-11-01'), (201, 2, 'Б-01', '2026-11-01');
INSERT INTO product (sku, name) VALUES ('F-10', 'Фильтр F-10');
INSERT INTO storage_cell (cell_id, label_code, zone, rack, tier, position, status) VALUES
    (1, 'Я01', 'Основная', 'Р01', 1, 1, 'active'),
    (2, 'Я02', 'Основная', 'Р01', 1, 2, 'active'),
    (3, 'Я03', 'Основная', 'Р01', 1, 3, 'active');

INSERT INTO warehouse_document (document_id, document_number, document_type, created_at) VALUES
    (30, 'П-30', 'receipt', '2026-11-26T05:00:00Z'),
    (10, 'П-10', 'receipt', '2026-11-26T06:00:00Z'),
    (20, 'П-20', 'receipt', '2026-11-26T07:00:00Z'),
    (40, 'М-01', 'transfer', '2026-11-26T08:00:00Z');
INSERT INTO lot (lot_id, lot_code, contract_id, sku, receipt_document_id, received_at,
                 receipt_expected_units, inspection_status) VALUES
    (30, '30', 201, 'F-10', 30, '2026-11-26T05:00:00Z', 20, 'accepted'),
    (10, '10', 101, 'F-10', 10, '2026-11-26T06:00:00Z', 12, 'accepted'),
    (20, '20', 101, 'F-10', 20, '2026-11-26T07:00:00Z', 5, 'accepted');
INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units) VALUES
    (30, 30, 1, 'in', 20), (10, 10, 1, 'in', 12), (20, 20, 3, 'in', 5);
UPDATE warehouse_document SET status = 'posted', posted_at = created_at WHERE document_type = 'receipt';

INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units) VALUES
    (40, 10, 1, 'out', 4), (40, 10, 2, 'in', 4);
UPDATE warehouse_document SET status = 'posted', posted_at = created_at WHERE document_id = 40;

INSERT INTO release_request (request_id, request_number, contract_id, sku, quantity_units,
                             recipient_reference, registered_at) VALUES
    (1, 'Р-01', 101, 'F-10', 10, 'Получатель А', '2026-11-26T08:15:00Z');
