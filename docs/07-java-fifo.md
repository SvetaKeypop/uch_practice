# Объектно-ориентированный подбор FIFO на Java

## Проверка этапа 6

На запрос 4 шт. Python выбирает партию 10 из Я02. Её приняли в 06:00 UTC, партию 20 — в 07:00 UTC. В проверочном запуске временно заменили ключ сортировки для партии 10 в Я02 временем перемещения, 08:00 UTC. Тест `test_movement_timestamp_would_change_result` тогда упал с фактическим результатом «партия 20, Я03, 4 шт.». С исходным ключом тот же тест прошёл.

## Диаграмма классов

![Диаграмма классов Java для FIFO](07-java-fifo-classes.svg)

- `FifoCli` читает общий файл, создаёт `FifoStrategy` и печатает один JSON-ответ на каждый `case_id`.
- `FifoJson` проверяет поля и типы JSON, создаёт `PickRequest` и список `StockRow`, вызывает стратегию и переводит результат обратно в поля общего контракта.
- `PickingStrategy` задаёт метод `plan(List<StockRow>, PickRequest): PickResult`. Через интерфейс адаптер вызывает подбор по уже проверенным данным. `FifoStrategy` реализует фильтрацию, подсчёт, сортировку и последовательный отбор.
- `PickRequest` хранит поклажедателя, договор, артикул и объём заявки. `StockRow` описывает доступный остаток партии в ячейке и время исходной приёмки. `PickLine` хранит партию, ячейку и отбираемое количество.
- `PickResult` — базовый класс результата. `PickResult.Success` хранит упорядоченный неизменяемый список `PickLine`. `PickResult.Shortage` хранит доступное и недостающее количество. `PickResult.InvalidInput` хранит один код из `PickResult.InputError`. Ветка результата определяет, какие поля появятся в JSON.

Для обновления диаграммы установленный Graphviz читает [исходник DOT](07-java-fifo-classes.dot).

```powershell
dot -Tsvg .\docs\07-java-fifo-classes.dot -o .\docs\07-java-fifo-classes.svg
```

## Сопоставление с Python

- В Python `plan_fifo` проверяет вход, фильтрует записи и вызывает `_build_pick_lines`. В Java `FifoJson.evaluate` проверяет вход, `FifoStrategy.plan` фильтрует записи и считает запас, а `buildPickLines` сортирует и набирает строки. Обе версии сортируют собственный список кандидатов и сохраняют входные данные.
- Python работает со списком словарей и целыми `int`. Java использует `List<StockRow>` и `List<PickLine>`, тип `int` для ID и штучных количеств, `long` для суммарного запаса и полей нехватки. Проверка диапазона отдельных целых одинакова. Python сравнивает проверенные строки дат фиксированного формата, Java сравнивает `Instant`. При равном времени обе версии сравнивают числовые `lot_id`, затем `cell_id`.
- Ошибки проверяются в одном порядке. Сначала проверяется форма распоряжения (`invalid_request`), потом количество (`invalid_quantity`), режим (`unsupported_mode`) и снимок (`invalid_snapshot`). Проверке подлежат и строки запасов других договоров. При нехватке обе версии возвращают `insufficient_stock`, доступное и недостающее количество.
- Для `n` строк снимка и `k` подходящих строк подбор занимает `O(n + k log k)` времени и `O(k)` дополнительной памяти на кандидатов и результат. При нехватке сортировка пропускается, время составляет `O(n)`. Адаптер Java хранит ещё `O(n)` типизированных строк при преобразовании уже прочитанного JSON. Порядок сложности указан для полей ограниченной длины.

## Сборка и запуск в Windows

Команды PowerShell выполняются из корня проекта. Сборка проверена на JDK 24.0.2, сверка выполнена с Python 3.12.3. Для JSON используется Gson 2.13.2 (Apache-2.0). [Артефакт Gson в Maven Central](https://central.sonatype.com/artifact/com.google.code.gson/gson/2.13.2)

```powershell
$JdkBin = "$env:ProgramFiles\Java\jdk-24\bin"
$Java = Join-Path $JdkBin "java.exe"
$Python = '.\.venv\Scripts\python.exe'
$BuildDir = Join-Path (Get-Location).Path "java\build"
$Classes = Join-Path $BuildDir "classes"
$Lib = Join-Path $BuildDir "lib"
New-Item -ItemType Directory -Force -Path $Classes, $Lib | Out-Null
$Gson = Join-Path $Lib "gson-2.13.2.jar"
if (-not (Test-Path -LiteralPath $Gson -PathType Leaf)) {
    $Uri = "https://repo.maven.apache.org/maven2/com/google/code/gson/gson/2.13.2/gson-2.13.2.jar"
    Invoke-WebRequest -Uri $Uri -OutFile $Gson -ErrorAction Stop
}
$ExpectedHash = "DD0CE1B55A3ED2080CB70F9C655850CDA86C206862310009DCB5E5C95265A5E0"
if ((Get-FileHash -LiteralPath $Gson -Algorithm SHA256).Hash -ne $ExpectedHash) {
    throw "SHA-256 mismatch for Gson"
}
$Sources = @(Get-ChildItem -LiteralPath .\java\src -Filter *.java -Recurse -File |
    Select-Object -ExpandProperty FullName)
& (Join-Path $JdkBin "javac.exe") -encoding UTF-8 -cp $Gson -d $Classes $Sources
if ($LASTEXITCODE -ne 0) { throw "Java compilation failed" }
$ClassPath = "$Classes;$Gson"
& $Java -cp $ClassPath warehouse.fifo.FifoCli .\fixtures\fifo-cases.json
& $Python -m tests.compare_fifo_implementations $Java $ClassPath
```

Команда Java печатает JSON-ответы. Без аргумента она открывает `fixtures/fifo-cases.json`. Команда сверки вызывает Java и Python на одном наборе, сохраняет порядок массива строк и сравнивает полные ответы с ручным эталоном из [общего файла примеров](../fixtures/fifo-cases.json). При несовпадении она печатает все три значения и завершается с кодом 1.

## Фактическая сверка

В сценарии `other_contract_does_not_cover_shortage` распоряжение на 8 шт. относится к А-01. По этому договору доступны 7 шт. Ещё 5 шт. по А-02 относятся к тому же поклажедателю и артикулу, но в отбор по А-01 не входят. Обе реализации вернули `insufficient_stock` с `available_units=7` и `missing_units=1`.

В каждой строке `PASS` напечатан общий результат Java, Python и ручного эталона.

```text
PASS earliest_allowed_lot_split_cells {"lines":[{"cell_id":1,"lot_id":10,"quantity_units":8},{"cell_id":2,"lot_id":10,"quantity_units":2}],"status":"ok"}
PASS insufficient_after_issue {"available_units":7,"missing_units":1,"status":"insufficient_stock"}
PASS other_contract_does_not_cover_shortage {"available_units":7,"missing_units":1,"status":"insufficient_stock"}
PASS equal_receipt_time_numeric_ids {"lines":[{"cell_id":2,"lot_id":2,"quantity_units":2},{"cell_id":10,"lot_id":2,"quantity_units":1},{"cell_id":1,"lot_id":10,"quantity_units":1}],"status":"ok"}
PASS moved_lot_keeps_receipt_priority {"lines":[{"cell_id":2,"lot_id":10,"quantity_units":4}],"status":"ok"}
PASS exact_available_quantity {"lines":[{"cell_id":2,"lot_id":10,"quantity_units":2},{"cell_id":3,"lot_id":20,"quantity_units":5}],"status":"ok"}
PASS wrong_sku {"available_units":0,"missing_units":4,"status":"insufficient_stock"}
PASS empty_stock {"available_units":0,"missing_units":1,"status":"insufficient_stock"}
PASS zero_quantity {"status":"invalid_quantity"}
PASS negative_quantity {"status":"invalid_quantity"}
PASS fractional_quantity {"status":"invalid_quantity"}
PASS exact_serial_not_supported {"status":"unsupported_mode"}
PASS other_picking_order_not_supported {"status":"unsupported_mode"}
PASS invalid_snapshot_row {"status":"invalid_snapshot"}
PASS missing_contract {"status":"invalid_request"}
15/15 matched in Python, Java and expected
```

Дополнительный прогон на временном файле дал 20 совпадений из 20. Он охватил приоритеты ошибок, формы записи числа, проверку UTC и календарных дат, некорректную строку другого договора и сумму больше `2 147 483 647`. Перестановка строк в копии эталона дала ожидаемое несовпадение и код 1.
