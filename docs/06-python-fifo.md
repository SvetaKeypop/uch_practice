# Процедурный подбор FIFO на Python

## Проверка этапов 1–5

1. По README можно определить параметры распоряжения, назначение Python и Java и состояние каждого этапа.
2. Для приёмки, размещения, перемещения, подготовки отбора, подтверждения выдачи и сверки описаны ошибка, последствие и способ проверки реакции приложения.
3. В IDEF0 распоряжение идёт через C3 в A3. Лист отбора передаётся в A4, где кладовщик физически сверяет товар и подтверждает выдачу. После подтверждения O2 содержит документ выдачи и строки расхода.
4. В ER-модели партии 10 и 20 могут иметь один артикул, а движения партии 10 могут указывать Я01 и Я02. Строка выдачи ссылается на партию, а партия через `receipt_document_id` ведёт к исходной приёмке.
5. Партия 30 принята раньше, но принадлежит Б по Б-01. Для А по А-01 доступны `8 + 4 + 5 = 17` шт. Ручной расход 8 шт. из Я01 и 2 шт. из Я02 оставляет у А 7 шт., у Б 20 шт. Это расчёт по модели.

## Как вручную пройти отбор

- [`plan_fifo(stock, request)`](../algorithms/fifo.py) проверяет входы и оставляет только строки с теми же поклажедателем, договором и артикулом. Для А-01 находит 17 шт. и передаёт подходящие строки на отбор. При запросе 8 шт. из остатка 7 возвращает доступное количество и недостачу в 1 шт.
- `_build_pick_lines` сортирует отдельный список по времени исходной приёмки, числовому ID партии и числовому ID ячейки. При запросе 10 шт. берёт меньшую из двух величин, остаток заявки или запас в строке. Из партии 10 берёт 8 шт. в Я01, затем 2 из 4 шт. в Я02 и останавливается. Снимок и распоряжение сохраняют свои значения и порядок строк.

## Запуск и фактические результаты

Обе команды выполнены из корня репозитория с Python 3.12.3. Достаточно стандартной библиотеки.

```powershell
$Python = '.\.venv\Scripts\python.exe'
& $Python -m algorithms.run_fifo_cases
& $Python -m unittest discover -s tests -v
```

### Общие сценарии Python и Java

`expected` берётся из [контрольного JSON](../fixtures/fifo-cases.json), `actual` возвращает Python.

```text
PASS earliest_allowed_lot_split_cells
  expected {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 1, "quantity_units": 8}, {"lot_id": 10, "cell_id": 2, "quantity_units": 2}]}
  actual   {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 1, "quantity_units": 8}, {"lot_id": 10, "cell_id": 2, "quantity_units": 2}]}
PASS insufficient_after_issue
  expected {"status": "insufficient_stock", "available_units": 7, "missing_units": 1}
  actual   {"status": "insufficient_stock", "available_units": 7, "missing_units": 1}
PASS other_contract_does_not_cover_shortage
  expected {"status": "insufficient_stock", "available_units": 7, "missing_units": 1}
  actual   {"status": "insufficient_stock", "available_units": 7, "missing_units": 1}
PASS equal_receipt_time_numeric_ids
  expected {"status": "ok", "lines": [{"lot_id": 2, "cell_id": 2, "quantity_units": 2}, {"lot_id": 2, "cell_id": 10, "quantity_units": 1}, {"lot_id": 10, "cell_id": 1, "quantity_units": 1}]}
  actual   {"status": "ok", "lines": [{"lot_id": 2, "cell_id": 2, "quantity_units": 2}, {"lot_id": 2, "cell_id": 10, "quantity_units": 1}, {"lot_id": 10, "cell_id": 1, "quantity_units": 1}]}
PASS moved_lot_keeps_receipt_priority
  expected {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 2, "quantity_units": 4}]}
  actual   {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 2, "quantity_units": 4}]}
PASS exact_available_quantity
  expected {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 2, "quantity_units": 2}, {"lot_id": 20, "cell_id": 3, "quantity_units": 5}]}
  actual   {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 2, "quantity_units": 2}, {"lot_id": 20, "cell_id": 3, "quantity_units": 5}]}
PASS wrong_sku
  expected {"status": "insufficient_stock", "available_units": 0, "missing_units": 4}
  actual   {"status": "insufficient_stock", "available_units": 0, "missing_units": 4}
PASS empty_stock
  expected {"status": "insufficient_stock", "available_units": 0, "missing_units": 1}
  actual   {"status": "insufficient_stock", "available_units": 0, "missing_units": 1}
PASS zero_quantity
  expected {"status": "invalid_quantity"}
  actual   {"status": "invalid_quantity"}
PASS negative_quantity
  expected {"status": "invalid_quantity"}
  actual   {"status": "invalid_quantity"}
PASS fractional_quantity
  expected {"status": "invalid_quantity"}
  actual   {"status": "invalid_quantity"}
PASS exact_serial_not_supported
  expected {"status": "unsupported_mode"}
  actual   {"status": "unsupported_mode"}
PASS other_picking_order_not_supported
  expected {"status": "unsupported_mode"}
  actual   {"status": "unsupported_mode"}
PASS invalid_snapshot_row
  expected {"status": "invalid_snapshot"}
  actual   {"status": "invalid_snapshot"}
PASS missing_contract
  expected {"status": "invalid_request"}
  actual   {"status": "invalid_request"}
15/15 passed
```

### Модульные тесты

- `test_shared_cases_and_input_preservation` ожидает совпадение всех ответов с эталонами и сохранение снимка и распоряжения после вызова.
- `test_movement_timestamp_would_change_result` ожидает 4 шт. партии 10 из Я02. Для контрольной подстановки времени переноса ожидает 4 шт. партии 20 из Я03.
- `test_quantities_must_be_positive_json_integers` ожидает `invalid_quantity` для логического значения, строки, числа с дробной или экспоненциальной записью и числа выше предела.
- `test_request_error_precedence` ожидает `invalid_request` при ошибке формы или поля, `invalid_quantity` при отсутствии количества, `unsupported_mode` для корректной заявки в другом режиме и `invalid_snapshot` для корректной заявки FIFO с некорректным снимком.
- `test_total_availability_can_exceed_the_per_row_limit` ожидает полную выдачу 2 147 483 647 шт. из более ранней партии при двух остатках такого размера. В тесте используются даты на обеих границах допустимого диапазона.
- `test_validates_rows_outside_the_requested_contract` ожидает `invalid_snapshot` при неверном типе, количестве, дате или лишнем поле в строке чужого поклажедателя.

```text
test_movement_timestamp_would_change_result (test_fifo.FifoTests.test_movement_timestamp_would_change_result) ... ok
test_quantities_must_be_positive_json_integers (test_fifo.FifoTests.test_quantities_must_be_positive_json_integers) ... ok
test_request_error_precedence (test_fifo.FifoTests.test_request_error_precedence) ... ok
test_shared_cases_and_input_preservation (test_fifo.FifoTests.test_shared_cases_and_input_preservation) ... ok
test_total_availability_can_exceed_the_per_row_limit (test_fifo.FifoTests.test_total_availability_can_exceed_the_per_row_limit) ... ok
test_validates_rows_outside_the_requested_contract (test_fifo.FifoTests.test_validates_rows_outside_the_requested_contract) ... ok

----------------------------------------------------------------------
Ran 6 tests in 0.001s

OK
```

Отдельно в проверочном запуске временно подставили время перемещения в ключ сортировки для партии 10 в Я02. Тест `test_movement_timestamp_would_change_result` завершился ожидаемым `FAIL`: фактический результат содержал партию 20 и Я03, а эталон — партию 10 и Я02. Подстановка действовала только во время этого запуска.
