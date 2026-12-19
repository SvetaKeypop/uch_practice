-- Demonstrate one recorded picking discrepancy followed by a confirmed recount.
INSERT INTO discrepancy (check_type, lot_id, cell_id, request_id, reference_quantity_units,
                         observed_quantity_units, reason, recorded_at, resolved_at) VALUES
    ('picking', 10, 2, 1, 2, 1, 'Учебный недобор при первой сверке, устранён после пересчёта',
     '2026-11-26T08:20:00Z', '2026-11-26T08:25:00Z');
INSERT INTO warehouse_document (document_id, document_number, document_type, created_at, request_id) VALUES
    (50, 'В-01', 'issue', '2026-11-26T08:26:00Z', 1);
INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units) VALUES
    (50, 10, 1, 'out', 8), (50, 10, 2, 'out', 2);
UPDATE warehouse_document
SET status = 'posted', posted_at = '2026-11-26T08:30:00Z', recipient_verified_at = '2026-11-26T08:29:00Z'
WHERE document_id = 50;

INSERT INTO release_request (request_id, request_number, contract_id, sku, quantity_units,
                             recipient_reference, registered_at) VALUES
    (2, 'Р-02', 101, 'F-10', 8, 'Получатель А', '2026-11-26T08:35:00Z');
