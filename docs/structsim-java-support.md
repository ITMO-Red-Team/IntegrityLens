# Поддержка синтаксиса Java в Structsim

**Для требований [#74](https://github.com/ITMO-Red-Team/IntegrityLens/issues/74) рекомендуем Java 17 без preview.** Это целевая версия для сдачи работ. При загрузке ZIP сервис проверяет формат архива. После приёма Structsim разбирает исходники без компиляции и без ограничения версии языка.

Из 25 примеров 19 дали структурные метки, ещё два получили нулевую оценку без меток. В четырёх случаях оба парсера отказали. **Один неразобранный файл исключает из сравнения весь его архив.**

## Где проходит граница Java 17

Стандартные примеры Java 8–17 прошли. Сопоставление типов в `switch` с `when` и разбор вложенных `record` из Java 21 тоже прошли, хотя `javac -source 17` их отклонил. Есть и обратный пример. Запись `cl\u0061ss` допустима для компилятора, но оба парсера её отвергли.

Для формы сдачи предлагаем формулировку «Используйте Java 17 без preview. Поддержка более нового синтаксиса не гарантируется». Если понадобится строго отклонять код новее Java 17, потребуется отдельная проверка уровня языка. По результату Structsim версию определить нельзя.

## Парсеры и условия проверки

Проверка [#76](https://github.com/ITMO-Red-Team/IntegrityLens/issues/76) от 16 декабря 2026 года на [`main` в коммите `3d3a079`](https://github.com/ITMO-Red-Team/IntegrityLens/commit/3d3a07952226b57c306cfc3683012b85a930b733). Метод `structsim-0.3.0+semgrep-1.180.0+core2+templates-f1a1796c`.

1. [Tree-sitter](https://github.com/ITMO-Red-Team/IntegrityLens/blob/3d3a07952226b57c306cfc3683012b85a930b733/tools/structsim/src/structsim/treesitter.py) читает байты файла. В [зависимостях](https://github.com/ITMO-Red-Team/IntegrityLens/blob/3d3a07952226b57c306cfc3683012b85a930b733/worker/requirements.txt) закреплены `tree-sitter==0.27.0` и `tree-sitter-java==0.23.5`. В строгом режиме дерево с `root_node.has_error` отбрасывается. Параметров версии Java и preview нет.
2. При отказе или недоступности Tree-sitter [воркер](https://github.com/ITMO-Red-Team/IntegrityLens/blob/3d3a07952226b57c306cfc3683012b85a930b733/worker/core/structsim.py) запускает `semgrep-core` 1.180.0 с `-lang java -json -full_token_info -dump_ast`. Таймаут на файл составляет 120 секунд. При успешном разборе без меток повторного вызова нет.
3. [Ядро](https://github.com/ITMO-Red-Team/IntegrityLens/blob/3d3a07952226b57c306cfc3683012b85a930b733/worker/core/v2.py) сравнивает каждый пример с одной контрольной программой. В обоих режимах фильтра шаблонов (`ignoreTemplates=false` и по умолчанию `true`) статусы совпали. Для расчёта использована эталонная реализация на Python.

## Результаты по конструкциям

В столбце «Java» указан релиз, в котором конструкция стала стандартной, либо период preview. Каждый результат относится к приведённому примеру. Число меток измерено до фильтрации шаблонов. «Оценка» означает, что по меткам рассчитано сходство. Проверяемый файл всегда на стороне B.

| Java | Проверенная конструкция | Tree-sitter | Метки | Результат воркера |
|---|---|---|---:|---|
| 8 | Лямбда и ссылка на метод `String::trim` | Разобрал | 5 | Оценка |
| 9 | `module example { requires java.logging; }` | Разобрал | 3 | Оценка |
| 9 | `try (resource)` с ранее объявленным ресурсом | Разобрал | 9 | Оценка |
| 10 | `var` в локальной переменной | Разобрал | 11 | Оценка |
| 11 | `var` в параметре лямбды | Разобрал | 8 | Оценка |
| 14 | `switch`-выражение, стрелочные ветки и `yield` | Разобрал | 11 | Оценка |
| 15 | Текстовый блок `"""` | Разобрал | 5 | Оценка |
| 16 | `record` только с компонентами | Разобрал | 0 | `0.0` без меток |
| 16 | `record` с компактным конструктором и методом | Разобрал | 16 | Оценка |
| 16 | Сопоставление с образцом в `instanceof String s` | Разобрал | 10 | Оценка |
| 17 | `sealed`, `permits`, `non-sealed` | Разобрал | 13 | Оценка |
| 21 | Тип в `case`, `case null` и условие `when` | Разобрал | 18 | Оценка |
| 21 | Вложенные record patterns в `instanceof` и `switch` | Разобрал | 24 | Оценка |
| 21–22, preview | Строковый шаблон `STR."Hello \{name}"` | Разобрал | 6 | Оценка |
| 22 | Безымянная локальная переменная `int _ = 1` | Разобрал | 9 | Оценка |
| 22 | Безымянный компонент в `case Point(int x, _)` | Разобрал | 10 | Оценка |
| 25 | Компактный исходник с `void main()` без объявления класса | Разобрал | 5 | Оценка |
| 25 | `import module java.base;` | Ошибка | — | `NOT_PARSED_B` |
| 25 | Проверка аргумента перед `super(n)` | Ошибка | — | `NOT_PARSED_B` |
| 23–26, preview | Примитивный образец `case int x` в `switch` по `long` | Разобрал | 10 | Оценка |
| Контроль | Unicode escape в ключевом слове `cl\u0061ss` | Ошибка | — | `NOT_PARSED_B` |
| Контроль | Метод `int` возвращает `String` | Разобрал | 5 | Оценка |
| Контроль | Пропущена `;` после `return 1` | Ошибка | 5 | Оценка через Semgrep |
| Контроль | Незавершённое объявление метода и класса | Ошибка | — | `NOT_PARSED_B` |
| Контроль | Файл содержит только комментарий | Разобрал | 0 | `0.0` без меток |

В контрольном прогоне `javac` 21.0.13.1 принял стандартные примеры с соответствующим `-source` от 8 до 21 и строковый шаблон с `-source 21 --enable-preview`. При `-source 17` он отклонил оба примера Java 21, ошибку типа, пропущенную точку с запятой и незавершённый метод. Примеры новее Java 21 проверены только в Structsim.

Версии конструкций сверены по описанию изменений языка для [Java 9–21](https://docs.oracle.com/en/java/javase/21/language/java-language-changes-release.html), [Java 22](https://docs.oracle.com/en/java/javase/22/language/java-language-changes.html) и [Java 23–26](https://docs.oracle.com/en/java/javase/26/language/java-language-changes-summary.html).

## Как ошибка влияет на результат

- **Нет меток.** Для `record` без методов и явного конструктора и файла с одним комментарием ядро возвращает `value: 0.0`, пустые `details` и `fragments`. Такие файлы не исключают архив.
- **Ошибка разбора.** Для пары с неразобранным файлом ядро возвращает `value: null`, `details: {}`, `fragments: []`. Код указывает сторону ошибки. В отдельном прогоне на шести файлах из 15 пар шесть получили оценку, две — `NOT_PARSED_A`, шесть — `NOT_PARSED_B` и одна — `NOT_PARSED_BOTH`. CLI завершился с кодом 0.
- **Архив с ошибкой.** Те же шесть файлов сгруппированы в четыре работы через [`worker.archives.similarity`](https://github.com/ITMO-Red-Team/IntegrityLens/blob/3d3a07952226b57c306cfc3683012b85a930b733/worker/archives.py). В одной работе лежали корректный и повреждённый файлы, в другой — файл с Unicode-экранированием ключевого слова. Из шести пар работ оценку сохранила только пара двух исправных архивов. Для обоих отказов проверены идентификаторы проблемных файлов.

Согласно [контракту API](contracts.md), для собственной неразобранной работы возвращаются `failed`, `NOT_PARSED`, `fileId` и `relativePath`. Из сравнения исправной работы исключаются ошибочные кандидаты. Если исключены все кандидаты, причина отказа — `PAIR_NOT_PARSED`. Загрузку ZIP через интерфейс отдельно проверили в [#82](https://github.com/ITMO-Red-Team/IntegrityLens/issues/82).

## Как воспроизвести

Запуск из корня репозитория в Linux с Python 3.12 и JDK 21. Скрипт содержит все примеры. Без флага `--javac` проверяются только парсеры, файловый контракт и агрегация архивов. Сообщения Semgrep в stderr для ошибочных примеров ожидаемы.

```bash
python3.12 -m venv .venv-java-support
source .venv-java-support/bin/activate
python -m pip install tree-sitter==0.27.0 tree-sitter-java==0.23.5 fastjsonschema==2.22.2
scratch_dir=$(mktemp -d)
python -m pip download --no-deps --only-binary :all: --require-hashes \
  -r worker/semgrep-requirements.txt -d "$scratch_dir"
python -m zipfile -e "$scratch_dir"/semgrep-*.whl "$scratch_dir/unpacked"
export SEMGREP_CORE=$(find "$scratch_dir/unpacked" -name semgrep-core -type f -print -quit)
chmod +x "$SEMGREP_CORE"
PYTHONPATH=tools/structsim/src STRUCTSIM_NATIVE=off CORE_THREADS=1 \
  python -m worker.bench.java_parser_support --javac
```
