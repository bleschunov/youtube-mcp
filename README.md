# YouTube MCP

Локальный сервер для управления каналами YouTube через MCP. Сервер общается
с клиентом по стандартным потокам ввода и вывода (stdio). Для первого запуска
учётные данные Google не нужны.

## Установка локальной сборки

Установите [uv](https://docs.astral.sh/uv/getting-started/installation/).
Из корня репозитория выполните команды для Python 3.14 и сборки пакета.

```sh
uv python install 3.14
make build
uvx --from dist/*.whl bleschunov-youtube-mcp --help
```

Для постоянной установки команды используйте `uv tool install dist/*.whl`.
Для запуска через `uvx` достаточно сохранить wheel на диске.

## Подключение к MCP-клиенту

В настройках клиента укажите абсолютный путь к своему файлу из `dist/`.
Пример для клиента с конфигурацией `mcpServers` выглядит так.

```json
{
  "mcpServers": {
    "youtube": {
      "command": "uvx",
      "args": [
        "--from",
        "/home/user/youtube-mcp/dist/bleschunov_youtube_mcp-0.1.0-py3-none-any.whl",
        "bleschunov-youtube-mcp"
      ]
    }
  }
}
```

Если клиент не находит `uvx`, укажите в `command` полный путь к программе.
После перезапуска клиента вызовите `list_channels`. До подключения первого
канала результат будет `{"channels": []}`.

Без подкоманды сервер ожидает сообщения MCP в stdin. В stdout идут только
ответы протокола, а диагностика выводится в stderr. Закрытие stdin завершает процесс.

## Проверки

```sh
make sync
make check
make build
make smoke
```

`make check` запускает Ruff, mypy и pytest с порогом покрытия 80%.
`make build` собирает исходный дистрибутив и wheel. Для `make smoke` в `dist/`
должен быть один wheel. Проверка запускает его через `uvx` в изолированном
окружении и проверяет инициализацию MCP, схемы инструментов, пустой список
каналов и завершение процесса. Тесты используют временные каталоги и не
обращаются к реальным каналам YouTube.
