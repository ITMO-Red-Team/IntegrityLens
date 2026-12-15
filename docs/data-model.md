# Модель данных

Целевая модель по требованиям v3 описывает хранение пользователей, заданий,
сдач ZIP-архивов и результатов Structsim и AI-детектора. Действующие форматы
обмена описаны в [контрактах](contracts.md), взаимодействие компонентов — в
[архитектуре](architecture.md).

## Как читать схемы

PK — первичный ключ, FK — внешний ключ, UK — уникальное значение.
Несколько полей с PK образуют составной первичный ключ. Пометка nullable
означает, что поле допускает NULL. Линии показывают связи: кружок — ноль,
черта — один, развилка — много. Время хранится в timestamptz.

## Пользователи, задания и сдачи

```mermaid
erDiagram
    users ||--o{ sessions : user_id
    users ||--o{ assignments : teacher_id
    users ||--o{ submission_slots : student_id
    assignments ||--o{ assignment_sources : assignment_id
    assignments ||--o{ assignment_sources : source_assignment_id
    assignments ||--o{ submission_slots : assignment_id
    submission_slots ||--o{ submissions : "assignment_id + student_id"
    submission_slots o|--o| submissions : current_submission_id
    submissions ||--|{ submission_files : submission_id

    users {
        UUID id PK
        TEXT full_name
        TEXT email UK
        TEXT password_hash
        TEXT role
        timestamptz created_at
    }
    sessions {
        BYTEA token_hash PK
        UUID user_id FK
        timestamptz expires_at
    }
    assignments {
        UUID id PK
        UUID teacher_id FK
        TEXT title
        TEXT submission_token UK
        BIGINT similarity_revision
        timestamptz created_at
        timestamptz deleted_at "nullable"
    }
    assignment_sources {
        UUID assignment_id PK,FK
        UUID source_assignment_id PK,FK
    }
    submission_slots {
        UUID assignment_id PK,FK
        UUID student_id PK,FK
        UUID current_submission_id FK "nullable"
        BOOL can_submit
    }
    submissions {
        UUID id PK
        UUID assignment_id FK
        UUID student_id FK
        TEXT archive_storage_key UK
        INT archive_size_bytes
        CHAR64 archive_sha256
        JSONB empty_directories
        timestamptz submitted_at
        timestamptz expires_at
    }
    submission_files {
        UUID id PK
        UUID submission_id FK
        TEXT relative_path
        TEXT storage_key UK
        BIGINT size_bytes
        CHAR64 sha256
    }
    object_deletions {
        TEXT storage_key PK
        timestamptz queued_at
    }
```

MinIO хранит оригинальный ZIP по ключу `submissions/{submissionId}/archive.zip`
и байты каждого извлечённого исходника по ключу
`submissions/{submissionId}/files/{fileId}.java`. Ключи формируются из UUID.
PostgreSQL хранит метаданные ZIP и каталог всех Java-файлов. Размер и SHA-256
относятся к сохранённым байтам соответствующего объекта.

Файл открывается по идентификатору в пределах сдачи. `relative_path` содержит
нормализованный относительный путь с разделителем `/`. Путь уникален в
пределах сдачи. Дерево восстанавливается из путей файлов и массива путей
пустых каталогов `empty_directories`. Каталог сдачи фиксируется при приёме
и доступен целиком, в том числе для файлов без совпадений.

### Доступ и источники

Исходники и результаты доступны преподавателю-владельцу только для текущих
сдач неудалённых заданий. Оригинальный ZIP хранится для внутреннего
использования. Студенту доступно подтверждение приёма текущей сдачи и
состояние попытки.

ФИО и `studentId` передаются с работами. Frontend скрывает ФИО до
переключения отображения и использует одну анонимную подпись для сдачи
в таблице и списках похожих работ. Email нормализуется удалением
пробелов по краям и приведением к нижнему регистру. Нормализованное
значение уникально. Пароль хранится как хеш.

Сессия связывает пользователя с хешем токена и сроком действия.
Регистрация создаёт учётную запись без сессии. Отдельный вход создаёт сессию
на 24 часа без продления при обращениях. Пароль содержит 8–128 символов.

При создании и замене набора разрешено до трёх источников. Превышение лимита отклоняет весь запрос.
Источники сравнения — другие неудалённые задания того же преподавателя. Удаление задания
скрывает его, закрывает ссылку сдачи и убирает его из набора источников.
Удаление задания не сокращает трёхлетний срок хранения сдач.

### Приём и повторная сдача

Сдача содержит один читаемый ZIP до 10 МБ (10 000 000 байт по умолчанию). Допустимы только каталоги
и файлы `.java` в строгой кодировке UTF-8. Как минимум один исходник
непустой. Приём проверяет, что пути остаются в пределах области
извлечения и уникальны после нормализации. При извлечении действуют
отдельно настроенные конечные лимиты общего распакованного объёма,
количества записей, размера файла и глубины вложенности. Сбой валидации
отклоняет весь архив. Синтаксис Java 17 проверяется во время анализа.

После записи ZIP и всех исходников в MinIO одна транзакция PostgreSQL
фиксирует сдачу и её каталог, обновляет `current_submission_id`, закрывает
попытку и ставит анализ в очередь. При сбое сохранения прежнее состояние
слота сохраняется, а уже записанные объекты удаляются через очередь
очистки. Сбой анализа оставляет сдачу принятой.

Сброс попытки преподавателем открывает повторную сдачу и сохраняет текущую
работу и её оценки. У новой сдачи собственный UUID. Указатель
`current_submission_id` меняется только после её приёма. Прежняя работа
остаётся в истории.
`submission_slots` хранит текущее состояние попытки студента по заданию,
`submissions` — всю историю его сдач.

### Хранение и удаление

Через три года после сдачи удаляются ZIP, все извлечённые исходники,
каталог и связанные результаты. Срок одинаков для текущих и заменённых
сдач. При удалении записей PostgreSQL ключи всех объектов ставятся в
`object_deletions` в той же транзакции. Очередь хранит каждый ключ до
подтверждения удаления объекта в MinIO и позволяет повторить очистку после сбоя.

## Прогоны и результаты

```mermaid
erDiagram
    assignments o|--o{ analysis_runs : assignment_id
    submissions ||--|{ submission_files : submission_id
    submissions o|--o{ analysis_runs : submission_id
    analysis_runs ||--o{ analysis_run_inputs : run_id
    submissions ||--o{ analysis_run_inputs : submission_id
    submission_files o|..o{ analysis_run_inputs : error_file_id
    analysis_run_inputs ||--o{ similarity_results : "run_id + a"
    analysis_run_inputs ||--o{ similarity_results : "run_id + b"
    analysis_runs ||--o| ai_results : run_id
    submission_files o|..o{ ai_results : error_file_id

    assignments {
        UUID id PK
        BIGINT similarity_revision
    }
    submissions {
        UUID id PK
    }
    submission_files {
        UUID id PK
        UUID submission_id FK
        TEXT relative_path
    }
    analysis_runs {
        UUID id PK
        TEXT method
        TEXT contract_version
        TEXT method_version
        JSONB params
        UUID assignment_id FK "nullable"
        BIGINT revision "nullable"
        UUID submission_id FK "nullable"
        TEXT status
        INT attempts
        INT max_attempts
        TEXT locked_by "nullable"
        timestamptz heartbeat_at "nullable"
        timestamptz created_at
        timestamptz started_at "nullable"
        timestamptz finished_at "nullable"
        TEXT error_code "nullable"
    }
    analysis_run_inputs {
        UUID run_id PK,FK
        UUID submission_id PK,FK
        TEXT scope
        TEXT parse_error_code "nullable"
        UUID error_file_id FK "nullable"
    }
    similarity_results {
        UUID run_id PK,FK
        UUID a PK,FK
        UUID b PK,FK
        DOUBLE_PRECISION value "nullable"
        TEXT reason_code "nullable"
        JSONB details
        JSONB fragments
    }
    ai_results {
        UUID run_id PK,FK
        DOUBLE_PRECISION score "nullable"
        JSONB suspicious
        TEXT reason_code "nullable"
        UUID error_file_id FK "nullable"
    }
```

Результат пары ссылается составными FK на входы `(run_id, a)` и `(run_id, b)`.
Поэтому обе работы пары принадлежат зафиксированному входу этого прогона.

### Два вида анализа

- Один прогон Structsim на `(assignment_id, revision, method)` фиксирует
  текущие сдачи задания (`target`) и прямых источников (`source`).
  Одна строка `similarity_results` содержит результат пары архивов.
- Один прогон AI на `(submission_id, method_version)` оценивает весь архив.
  Изменение набора источников использует существующую AI-оценку этой сдачи.

Оба метода получают весь каталог файлов своих входных сдач. Оценка Structsim
для пары архивов — симметричное покрытие структурных меток: доля меток обоих
архивов, попавших в совпадающие фрагменты, `(покрыто_A + покрыто_B) / (меток_A + меток_B)`;
пересекающиеся позиции каждого файла учитываются один раз, пустые архивы дают 0.
AI использует среднее по файлам с весами по размеру в байтах.
При фиксированных входах, параметрах и версиях Structsim воспроизводит
оценки и ранжирование. Для AI это требование не применяется.

Для `n` целевых работ и `m` работ источников сравниваются
`n × (n − 1) / 2 + n × m` пар. Пары источник–источник не нужны.
Порядок UUID в паре канонический: `a < b`. При отсутствии пар прогон сходства
пропускается; оценка сходства работы получает `not_applicable`.

### Фрагменты и ошибки

- Элемент `similarity_results.fragments` содержит координаты обеих сторон
  пары. Каждая сторона указывает `fileId` своего архива и включительный
  диапазон строк `startLine`–`endLine` с нумерацией от 1.
- Элемент `ai_results.suspicious` содержит `fileId` в архиве прогона и
  диапазон байтов `[startByte, endByte)` от начала сохранённого UTF-8 файла.
- Ошибка разбора собственной работы хранится у её входа Structsim в
  `analysis_run_inputs.parse_error_code` с `error_file_id`. Причина ошибки
  пары хранится в `similarity_results.reason_code`. Проблемный файл каждой
  стороны определяется по входу прогона. AI хранит причину
  в `ai_results.reason_code` и ссылку на проблемный файл в `error_file_id`,
  если ошибка связана с файлом. Путь берётся из каталога сдачи.

При публикации проверяется принадлежность каждого `fileId` соответствующей
сдаче и допустимость диапазона. Для `analysis_run_inputs.error_file_id`
принадлежность проверяется составным FK `(submission_id, error_file_id)`
к уникальной паре `(submission_id, id)` в `submission_files`. При публикации
AI-результата принадлежность `ai_results.error_file_id` сверяется со сдачей
из `analysis_runs.submission_id`.

### Ревизии

Новая сдача, замена работы, изменение источников или их работ создают новую
ревизию. API читает только результаты актуальной ревизии. Старый прогон не
должен публиковать результат как актуальный после изменения входа.

### Очередь и публикация

Состояния: `queued → running → done | failed | cancelled`.
Временный сбой или истечение аренды допускают повтор в пределах `max_attempts`.
Захват выполняется через `FOR UPDATE SKIP LOCKED`.

При публикации транзакция проверяет аренду, номер попытки и ревизию.
Устаревшие прогоны отменяются. `done` допускает ошибки отдельных пар или файлов;
ошибочная оценка хранится как `NULL` с кодом причины. Ноль — успешная оценка.

## Оценки для интерфейса

Каждый метод независимо получает состояние `ok`, `pending`, `failed` или
`not_applicable`. У `ok` числовая оценка от 0 до 1, у остальных состояний
значение `NULL`. При `failed` возвращаются причина и путь проблемного
файла, если он известен.

Сходство остаётся `pending`, пока ожидаются требуемые пары. Итоговая
оценка — максимум успешных пар. Ошибка разбора любого файла самой сдачи
даёт `failed`. Пары с неразобранными кандидатами исключаются из максимума.
Если такие ошибки исключили все сравнения, сходство получает `failed`
с причиной сравнения. Если кандидатов изначально нет, применяется
`not_applicable`. Другие сбои сравнения дают `failed`. Результаты
успешных пар доступны для просмотра.

Для AI сбой анализа любого файла даёт `failed` всей сдаче. Готовая оценка
одного метода доступна независимо от состояния другого.

Список сортируется по выбранному методу: Structsim (по умолчанию) или AI.
Оценки идут по убыванию, при равенстве — по UUID, NULL в конце.
Работа завершена, когда оба метода имеют терминальное состояние.
Общая оценка и версия политики объединения не хранятся.

## Ограничения целостности

`current_submission_id` ссылается на сдачу того же задания и студента.
При записи backend проверяет роль преподавателя-владельца и роль студента.
Одновременный приём двух работ сериализуется по паре `(assignment_id, student_id)`.

Для прогона Structsim обязательны `assignment_id` и `revision`,
`submission_id` отсутствует. Для AI обязателен `submission_id`,
`assignment_id` и `revision` отсутствуют. AI-воркер получает все файлы
одной сдачи на прогон БД.

Сброс попытки атомарно сравнивает `expectedSubmissionId` с текущей сдачей.
Несовпадение не изменяет слот. Исторические сдачи не доступны через HTTP API.

## Реализация хранения

- Изменения заданий и сдач одного преподавателя сериализуются блокировкой его записи.
  Слот первой сдачи создаётся в транзакции приёма. Текущая сдача проверяется составным FK.
- При смене версии AI для текущих сдач создаются прогоны новой версии.
  Для иной конфигурации модели используется отдельная версия метода.
- При изменении текущих сдач обновляются ревизии задания и его прямых потребителей.
  Взаимные связи источников допустимы. Самоссылки запрещены.
- Перед загрузкой в MinIO ключи ZIP и исходников добавляются в очередь
  удаления. Записи очереди блокируются на время загрузки и снимаются в
  транзакции приёма. При истечении срока хранения backend очищает ссылку
  текущего слота и пересчитывает зависимые ревизии.

`CHAR64` на схемах означает SQL `CHAR(64)`, `DOUBLE_PRECISION` —
`DOUBLE PRECISION`. Поля с пометкой `nullable` допускают `NULL`.
Таблицы `assignments`, `submissions` и `submission_files` на второй схеме
показаны сокращённо.
