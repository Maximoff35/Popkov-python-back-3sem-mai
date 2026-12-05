# Python Backend

## Course Service

Сервис курса на FastAPI. Управляет пользователями, курсами, заданиями, сдачами и итоговыми оценками. После приёма сдачи запускает фоновую автоматическую проверку. Данные хранятся в памяти процесса.

### Установка зависимостей

``` bash
cd course-service
uv sync
```

### Настройка окружения

Создайте файл `.env` в директории `course-service`.

``` env
APP__HOST=127.0.0.1
APP__PORT=8888
APP__LOG_LEVEL=info
JWT_SECRET=<длинный-случайный-секрет>
```

Для автопроверки используются `GRADER_URL` (по умолчанию `http://127.0.0.1:8899/grade`), `GRADER_TIMEOUT` (2 секунды) и `GRADER_MAX_CONCURRENCY` (3 запроса). Добавьте эти параметры в `.env`, чтобы изменить значения.

Для ручной локальной проверки можно задать `DEV_BOOTSTRAP_ADMIN=true`. При запуске будет создан администратор с ID `1`. Для защищённых маршрутов передавайте `Authorization: Bearer <JWT>`. Токен администратора подписывается `JWT_SECRET` алгоритмом HS256 и содержит `sub` со строковым ID `"1"`, `role` со значением `admin` и срок действия `exp`.

### Запуск

Из директории `course-service` запустите проверяющий сервис в отдельном терминале.

```bash
uv run uvicorn src.external_grader:app --host 127.0.0.1 --port 8899
```

Во втором терминале из той же директории запустите Course Service.

``` bash
uv run uvicorn src.main:app --host 127.0.0.1 --port 8888 --env-file ".env" --workers 1 --log-level info --no-access-log --log-config log-config.yaml
```

После запуска доступны:

-   `http://127.0.0.1:8888/service`
-   `http://127.0.0.1:8888/docs`
-   `http://127.0.0.1:8888/openapi.json`

### Тесты

``` bash
uv run pytest
```

### Эксперимент с конкурентностью

```bash
uv run python -m scripts.concurrency_experiment
```

Скрипт отправляет шесть запросов и имитирует задержку HTTP-ответа через `httpx.MockTransport`. В таблице приведено время обработки всех шести запросов.

| Задержка ответа | Лимит 1 | Лимит 2 | Лимит 3 |
| --- | ---: | ---: | ---: |
| 0,1 с | 0,659 с | 0,326 с | 0,219 с |
| 0,2 с | 1,217 с | 0,611 с | 0,421 с |

Пиковое число одновременных запросов во всех прогонах совпало с лимитом. При задержке 0,2 с увеличение лимита с 1 до 3 сократило общее время с 1,217 до 0,421 с.

### Проверка качества кода

``` bash
uv run pylint ./src --rcfile pyproject.toml
uv run mypy ./src --config-file pyproject.toml
uv run ruff check ./src --config pyproject.toml
uv run black --check ./src
uv run radon hal src
uv run radon cc src -s
uv run radon mi src -s
uv run isort ./src --check
```
