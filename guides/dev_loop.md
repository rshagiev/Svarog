# Быстрый dev-цикл без постоянного `make dev-reload`

## 1. Один раз подготовьте окружение
1. Скопируйте пример env: `cp .env.sample .env` и при необходимости укажите `DATABASE_URL`.
   - Для live-чата: `cp .env.local.example .env.local`, затем укажите `SVAROK_LLM_API_KEY=...` (файл `.env.local` уже в `.gitignore`).
   - Для локальной модели на Mac проще всего Ollama: `./scripts/ollama_local_llm_smoke.sh` (поставит/поднимет Ollama, скачает модель и проверит запрос через gateway harness).
2. Поставьте зависимости в editable-режиме: `make install`.
3. Соберите и поднимите весь стек: `make dev-up` (включает PostgreSQL, gateway, leshiy, svarok, worker и пр.).

После этого docker-compose остаётся запущенным и уже использует свежие образы, так что дальше вы работаете в быстром цикле без полного рестарта.

## 2. Горячий цикл для Gateway
1. Выполните `make gateway-hot`.
2. Скрипт:
   - гарантирует, что postgres/leshiy/worker/svarok продолжают работать в docker-compose;
   - останавливает контейнер gateway, освобождая порт 8000;
   - запускает локальный `uvicorn services.gateway.api:app --reload` прямо из исходников.
3. Теперь любое сохранение Python-файла в Gateway автоматически перезапустит только этот процесс, а логи и брейкпойнты попадут в ваш терминал.

> **Важно.** В hot-режиме gateway бежит на хосте и больше не видит контейнеры по DNS-именам. Пропишите `TOOLGATE_PORT=8082` (или другой порт) в `.env` и `infra/compose/.env`, убедитесь, что `docker compose up -d toolgate` публикует `127.0.0.1:$TOOLGATE_PORT->8080`, и скрипт `make gateway-hot` сам выставит `TOOLGATE_URL=http://localhost:$TOOLGATE_PORT`. Без этого `/chat/send` упрётся в `reason=upstream_error`.

## 3. Возврат Gateway в контейнер
Когда нужно проверить сборку внутри образа (или закончить сессию hot-reload), запустите `make gateway-cold`. Скрипт убьёт локальный `uvicorn` и снова поднимет docker-сервис gateway, не трогая остальные контейнеры.

## 4. Правки в остальных сервисах
Если вы меняете worker/toolgate/leshiy и т.п., не делайте `make dev-reload`. Пересоберите только нужный сервис:

```bash
GIT_SHA=$(git rev-parse HEAD) \
BUILD_TIME=$(date -u +%Y-%m-%dT%H:%M:%SZ) \
docker compose --env-file infra/compose/.env \
  -f infra/compose/docker-compose.yml \
  up -d --build worker
```

Команда пересоберёт и перезапустит один контейнер, оставив остальной стек нетронутым. Замените `worker` на нужный сервис.

## 5. Скрипты, тесты и линтеры
Инструменты из `scripts/` и тесты гоняйте напрямую через хостовый Python (`make test`, `make lint`, `python scripts/...`). Они не зависят от docker-compose, поэтому никакие рестарты не нужны.

## 6. Когда всё-таки нужен `make dev-reload`
Используйте полный перезапуск лишь в редких случаях:
- docker-compose завис, и даже `docker compose ps`/логи показывают проблемы;
- нужно перебрать все образы с нуля после обновления базовых слоёв или `pip` зависимостей внутри Dockerfile;
- UI продолжает отдавать старый стейт даже после `gateway-hot`/адресных пересборок.

Команда `make dev-reload` выполняет `down` → `up --build` для всего стека, поэтому занимает больше всего времени — держите её как last resort.
