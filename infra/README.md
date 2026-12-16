# Инфраструктура

Compose запускает frontend, API, PostgreSQL, MinIO и воркеры Structsim и AI. Для v3 используются чистые тома PostgreSQL и MinIO. Имя проекта по умолчанию — `integritylens-v3`.

Передайте настройки через окружение или отдельный `.env`. Для ссылок сдачи задайте `INTEGRITYLENS_PUBLIC_BASE_URL`. По умолчанию API доступен на `127.0.0.1:8080`. На сервере разместите HTTPS reverse proxy перед API, чтобы браузер отправлял Secure-cookie.

```sh
docker compose --env-file .env -f infra/docker-compose.yml up --build -d --wait
```

AI-образ скачивает проверяемый архив с моделью при сборке. Дайте Docker не менее 6 ГиБ памяти для сборки AI-образа и запуска модели. При смене артефакта обновите `AICODE_MODEL_URL`, `AICODE_MODEL_SHA256` и `AI_METHOD_VERSION`. При выпуске новой версии Structsim обновите `STRUCTSIM_METHOD_VERSION`, чтобы воркер и API использовали одну версию.

## Ограничения архивов

| Переменная | По умолчанию | Значение |
|---|---:|---|
| `ARCHIVE_MAX_SIZE` | 10000000 | Размер ZIP в байтах |
| `ARCHIVE_MAX_UNCOMPRESSED` | 100000000 | Общий объём исходников в байтах |
| `ARCHIVE_MAX_FILE_SIZE` | 5000000 | Размер одного исходника в байтах |
| `ARCHIVE_MAX_ENTRIES` | 1000 | Число файлов и каталогов |
| `ARCHIVE_MAX_DEPTH` | 20 | Глубина каталогов |
| `ARCHIVE_REQUEST_LIMIT` | 11MB | Размер запроса с multipart-заголовками |

Задавайте положительные значения через окружение Compose. При увеличении
размера ZIP учитывайте лимит запроса и `client_max_body_size` в nginx.
Исходники распаковываются в памяти максимум для двух одновременных сдач.

## Сквозная проверка

Из корня репозитория:

```sh
python3 -m pip install -r infra/requirements.txt
API_PORT=18080 MAINTENANCE_INTERVAL=PT2S docker compose -p integritylens-check \
  -f infra/docker-compose.yml up --build -d --wait
python3 infra/smoke_test.py --base http://localhost:18080
```

Сквозной тест проверяет все операции OpenAPI на поднятом приложении и оставляет тестовые задания и пользователей в выбранной БД. На CI используется реальный Structsim и тестовый AI. Для такого запуска задайте `AI_BUILD_TARGET=ai-mock-worker`, `AI_ENGINE=mock` и `AI_METHOD_VERSION=aicode-mock/1`. При `AI_MOCK_SCENARIO=partial` сквозной тест запускается с флагом `--expect-ai-failure`.

Тесты аренды и удаления объектов запускаются против того же тестового Compose:

```sh
API_PORT=18080 docker compose -p integritylens-check -f infra/docker-compose.yml \
  run --rm --no-deps worker-structsim python -m unittest discover -s worker/tests -v
```

Удаление отдельного тестового окружения вместе с его томами:

```sh
docker compose -p integritylens-check -f infra/docker-compose.yml down -v
```

## Проверка через браузер

Frontend доступен по `http://localhost:3000`; `/api` проксируется в backend.
В Docker-сборке моки отключены. Для другого порта задайте `WEB_PORT` и
соответствующий `INTEGRITYLENS_PUBLIC_BASE_URL`, чтобы ссылки сдачи открывали frontend.
На localhost браузер принимает Secure-cookie по HTTP; для внешнего стенда нужен HTTPS.

После запуска Compose:

```sh
cd web
npm ci
npx playwright install chromium
npm run test:e2e
```

Для другого адреса задайте `E2E_BASE_URL`. Тест создаёт отдельные аккаунты
преподавателя и двух студентов, проходит сдачу, сравнение с источником,
пересдачу и удаление задания. Он проверяет собранный frontend и настоящий API,
PostgreSQL и MinIO, без MSW. На CI AI работает в режиме mock, Structsim — real.
Отчёты и трассировки неудачных запусков сохраняются в `web/playwright-report`
и `web/test-results`. Для проверки из Vite запустите `VITE_USE_MOCKS=false npm run dev`
и укажите `INTEGRITYLENS_PUBLIC_BASE_URL=http://localhost:5173` у backend.
