# Сценарий защиты складского приложения

Тема демонстрации — приёмка, перемещение и выдача штучного товара с ответственного хранения. Если работаете в репозитории, проверьте текущую версию командами `git log -1 --oneline` и `git status --short`, затем выполните тесты из README. Все клиенты, партии и адреса в демонстрации учебные.

## Запуск пустого склада

Запустите из корня проекта в PowerShell 7 после подготовки окружения по README. Каждый запуск создаёт новую базу. Скопируйте напечатанный путь, если планируете сверку во второй консоли.

```powershell
$Python = '.\.venv\Scripts\python.exe'
$env:WAREHOUSE_DB_PATH = Join-Path $PWD ("data/defense-" + [guid]::NewGuid() + ".sqlite3")
& $Python -m db.init_db work --path $env:WAREHOUSE_DB_PATH
if ($LASTEXITCODE -ne 0) { throw 'Показ остановлен. Новая база не создана.' }
Write-Output $env:WAREHOUSE_DB_PATH
& $Python -m streamlit run app.py --server.address 127.0.0.1
```

## Действия и ожидаемые результаты

1. На «Настройке склада» введите «Учебный склад». Создайте Я01, Я02 и Я03 в зоне «Основная», стеллаж Р01, ярус 1, позиции 01–03. Подтвердите адреса. Откроется пустой список заявок. В «Ячейках» покажите Я01, её полный адрес и статус «Активна».
2. В «Справочниках» зарегистрируйте поклажедателей А и Б, их договоры А-01 и Б-01 от 1 ноября 2026 года и артикул F-10 «Фильтр F-10».
3. В «Приёмке» проведите П-30 по Б-01, партия 30, Я01, 20 шт. в 05:00 UTC. Затем проведите П-10 по А-01, партия 10, Я01, 12 шт. в 06:00 UTC, и П-20 по А-01, партия 20, Я03, 5 шт. в 07:00 UTC. Дата всех приёмок — 26 ноября 2026 года. Укажите одинаковые ожидаемые и фактические количества, отметьте годность и подтвердите адреса.
4. В «Перемещении» проведите М-01 на 4 шт. партии 10 из Я01 в Я02. В остатках по А проверьте 8 шт. в Я01, 4 шт. в Я02 и 5 шт. в Я03. У А должно быть 17 шт.
5. В «Заявках на выдачу» создайте Р-01 по А-01 на 10 шт. Укажите получателя «Получатель А». Лист FIFO предлагает партию 10 в двух строках — 8 шт. из Я01 и 2 шт. из Я02. Сверьте партию, адреса, фактическую сборку и получателя по учебному распоряжению. Введите 8 и 2, отметьте сверку получателя и проведите выдачу. Откройте из строки В-01 исходную приёмку П-10 и договор А-01.
6. Проверьте остатки. По А-01 остаются 2 шт. партии 10 в Я02 и 5 шт. партии 20 в Я03. По Б-01 остаются 20 шт. партии 30 в Я01. Создайте Р-02 на 8 шт. по А-01 и объясните сообщение «доступно 7 шт., не хватает 1 шт.». По Р-02 покажите переход к остаткам. Для дополнительной проверки зарегистрируйте заявку на 4 шт. и получите 2 шт. из Я02 и 2 шт. из Я03. Этот лист оставьте без проведения.

Выполните сверку в этой же консоли после остановки сервера через Ctrl+C. Во второй консоли сначала присвойте переменной окружения напечатанный путь.

```powershell
& .\.venv\Scripts\python.exe -m db.reconcile $env:WAREHOUSE_DB_PATH --request 2 --lot 2 --cell 2
Remove-Item Env:WAREHOUSE_DB_PATH
```

При точном порядке трёх приёмок внутренний ID партии с кодом 10 равен 2. В экране кладовщик использует код на этикетке.

На репетиции 28 ноября 2026 года настройка, приёмки по двум договорам, перенос, выдача и отказ выполнены через формы Streamlit на пустой временной базе. По итогам Р-01 выдано 10 шт., по Р-02 не хватает 1 шт., итоговые остатки А и Б — 7 и 20 шт.

## Один контрольный случай Python и Java

Выполните команды в корне проекта. Они используют установленный JDK и проверенную библиотеку Gson из [сборки этапа 7](07-java-fifo.md#сборка-и-запуск-в-windows).

```powershell
$Python = '.\.venv\Scripts\python.exe'
$JdkBin = Join-Path $env:ProgramFiles 'Java\jdk-24\bin'
$Java = Join-Path $JdkBin 'java.exe'
$Javac = Join-Path $JdkBin 'javac.exe'
$Gson = (Resolve-Path '.\java\build\lib\gson-2.13.2.jar').Path
$Classes = [IO.Directory]::CreateTempSubdirectory('warehouse-defense-java-').FullName
$Sources = @(Get-ChildItem -LiteralPath .\java\src -Filter '*.java' -Recurse -File |
    Select-Object -ExpandProperty FullName)
& $Javac -encoding UTF-8 -cp $Gson -d $Classes $Sources
if ($LASTEXITCODE -ne 0) { throw 'Сборка Java завершилась ошибкой.' }
$Suite = Get-Content -LiteralPath .\fixtures\fifo-cases.json -Raw -Encoding UTF8 | ConvertFrom-Json
$Only = @($Suite.cases | Where-Object { $_.case_id -eq 'earliest_allowed_lot_split_cells' })
if ($Only.Count -ne 1) { throw 'Контрольный случай не найден.' }
$CaseFile = Join-Path $Classes 'defense-fifo-case.json'
$Json = @{ cases = $Only } | ConvertTo-Json -Depth 20
[IO.File]::WriteAllText($CaseFile, $Json, [Text.UTF8Encoding]::new($false))
& $Python -m tests.compare_fifo_implementations $Java "$Classes;$Gson" --fixtures $CaseFile
```

Ожидаемый вывод — `1/1 matched in Python, Java and expected`. В ответе две строки партии 10, сначала 8 шт. ячейки 1, затем 2 шт. ячейки 2. В файле теста эти числовые идентификаторы соответствуют Я01 и Я02.

## Перевод фрагмента профессионального источника

[Microsoft Learn, Location directive inventory picking aging, сценарий 1](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/location-directive-inventory-picking-aging#scenario-1-set-up-and-use-fifo-location-aging). Обновление от 03.10.2025. Учебный фрагмент для согласования с руководителем.

> The FIFO strategy finds the location that contains the oldest aging date, and it allocates picking based on that aging date.

**Перевод.** Стратегия FIFO находит ячейку с самой ранней датой поступления запасов и на основании этой даты назначает отбор.

В примере Microsoft сравниваются места хранения. В нашем проекте датой поступления считается время исходной приёмки партии. Поэтому при переносе партии на другой адрес её приоритет сохраняется.

| English | Русский |
|---|---|
| storage agreement | договор хранения |
| depositor | поклажедатель |
| lot | партия |
| storage bin | ячейка хранения |
| picking list | лист отбора |
| release request | распоряжение на выдачу |
| stock discrepancy | расхождение остатков |

## Короткое выступление на английском

Good afternoon. My internship project is a warehouse workstation for goods held under storage agreements. I will start with an empty warehouse, create a bin address, and show how a clerk records the receipt and transfer of goods.

The picking rule is first in, first out. The program first limits available stock to the depositor, storage agreement, and item on the release request. It then orders the eligible lots by their original receipt time. In the example, the request is for ten units. The picking list shows eight units in bin Ya01 and two units in bin Ya02, both from lot ten.

After the clerk verifies the pick and the recipient, the issue is posted in a single transaction. The next request is for eight units, and the system reports that only seven are available. Python and Java produced the same results in all fifteen shared tests. The application is a prototype tested with demonstration data.

## Вопросы к защите

- **Почему партия 30 принята раньше, а в отбор попала партия 10?** Сначала применяются условия А, А-01 и F-10. Партия 30 хранится по Б-01. Затем внутри разрешённого набора применяется FIFO.
- **Что определяет порядок при равном времени?** Числовой ID партии, затем числовой ID ячейки. Перемещение сохраняет время исходной приёмки.
- **Из чего складывается остаток 7 шт.?** Из 2 шт. партии 10 в Я02 и 5 шт. партии 20 в Я03. Поэтому заявке на 8 шт. по А-01 недостаёт одной штуки. Запас по другому договору А учитывается отдельно.
- **Когда расход попадает в журнал?** После проверки фактических строк, получателя и повторного FIFO в транзакции `BEGIN IMMEDIATE`. Статус документа и движения фиксируются одной транзакцией.
- **Что произойдёт при двойном подтверждении?** Повтор вернёт тот же проведённый документ. По распоряжению возможен один окончательный расходный документ.
- **Что происходит при недоборе или изменении остатка?** При недоборе указывают причину. До пересчёта вся спорная позиция недоступна для выдачи и перемещения. По Р-01 при сборке 8 + 1 в Я02 блокируются 4 шт. партии 10. У А в учёте остаётся 17, для других заявок доступно 13. При изменении допустимого листа приложение показывает новые строки и запрашивает повторное подтверждение.
- **Почему интерфейс вызывает Python?** На типовой заявке выигрыш подготовленного ядра Java составил около 2 мкс. Отдельный запуск JVM и подготовка входа увеличивают задержку и требуют JDK.
- **На какие выводы хватает учебного эксперимента?** Проверены корректность подбора, транзакции, экранные сценарии и замеры ядра. Экономия времени оператора требует отдельного наблюдения по подготовленной методике.

[Протокол испытаний](14-warehouse-verification.md) · [Замеры и методика опыта](15-fifo-comparison.md)
