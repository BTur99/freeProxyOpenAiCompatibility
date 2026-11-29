# Cursor

Статус: **несовместим** с Cursor 3.32.10 (проверено 2026-11-28).

## Почему это не работает

- В Cursor IDE 3.32.10 больше нет настройки **Override OpenAI Base URL**, а
  настройки моделей не принимают произвольный OpenAI-совместимый эндпоинт.
- Cursor Agent CLI (`cursor-agent`, сборка `2026.11.22`) использует
  проприетарный API Cursor. При указании шлюза через
  `--endpoint http://127.0.0.1:8080/v1` он вызвал
  `POST /v1/auth/exchange_user_api_key` и получил 404 — он не говорит на
  протоколе OpenAI Chat Completions.

Поэтому `freeproxy-setup --agent cursor` только печатает значения; настроить
Cursor он не может.

## Альтернативы

Используйте агент с нативной поддержкой OpenAI-совместимых провайдеров:

- OpenCode (проверено);
- Codex CLI ≤ 0.80.x (проверено) или мост Responses для более новых версий;
- Continue (проверено через CLI);
- Cline / Roo Code (проверено вручную в UI).

Старые сборки Cursor, где ещё была настройка OpenAI base URL, могут работать,
но закреплять старую сборку IDE не рекомендуется, и с этим шлюзом она не
проверялась. Если Cursor вернёт эту настройку, используйте значения ниже.

## Значения (для справки)

- Base URL: `http://127.0.0.1:8080/v1`
- API key: клиентский ключ из `FP_API_KEYS` (никогда не вставляйте его в файл в
  этом репозитории)
- Model ID: `auto`, `coding`, `reasoning`, `fast`, `vision` или namespaced ID,
  например `deepseek/deepseek-chat`

## Ограничения

- В Cursor 3.32.10 нет настройки **Override OpenAI Base URL**, поэтому значения
  выше нельзя применить в IDE.
- Cursor Agent CLI (`cursor-agent`) говорит на проприетарном API Cursor и не
  работает со шлюзом (`/v1/auth/exchange_user_api_key` → 404).
- В этой версии режимы vision и reasoning не доступны внешнему
  OpenAI-совместимому шлюзу.
- `freeproxy-setup --agent cursor` работает только как справка: он не может
  настроить ни IDE, ни CLI.

## Свидетельства проверки

```text
POST http://127.0.0.1:8080/v1/auth/exchange_user_api_key -> 404
agent: "Warning: The provided API key is invalid."
```

В интерфейсе настроек IDE 3.32.10 нет поля `Override OpenAI Base URL`.
