# IntegrityLens

Backend для приёма ZIP-архивов с исходниками Java 17 и анализа с помощью Structsim. Исходники хранятся в MinIO, задания, очередь и результаты — в PostgreSQL.

## Запуск backend

```sh
docker compose -f infra/docker-compose.yml up --build -d --remove-orphans --wait
```

Compose использует тома проекта `integritylens-v3`. Flyway применяет миграции при запуске API. Перед обновлением ознакомьтесь с [изменениями схемы](infra/README.md#обновление).

- [Swagger UI](http://localhost:8080/swagger-ui.html)
- [OpenAPI](http://localhost:8080/openapi.yaml)
- [Healthcheck](http://localhost:8080/api/health)

```sh
docker compose -f infra/docker-compose.yml logs -f api worker-structsim
docker compose -f infra/docker-compose.yml down
```

Настройки чистого развёртывания и HTTP-проверка описаны в [infra/README.md](infra/README.md). Схема, архитектура и контракты доступны на [сайте документации](https://itmo-red-team.github.io/IntegrityLens/). Локальную сборку сайта описывает [docs/contributing.md](docs/contributing.md).
