# API_SPEC — Local Mock Backend (Jan 2015 Dev Build)

Все эндпоинты и ключи ниже подтверждены строками из DLL в `<build-dir>/`. Ничего не выдумано; неподтверждённые структуры помечены `TODO/ASSUMPTION`.

## 1. Version Config
- **Метод**: `GET`
- **Оригинальный URL**: `<removed-external-host>/files/onlineversionconfig.json`
- **Переопределение**: cvar `online_VersionConfigResource`
- **Источник**: `game.online.dll` (`onlineversionconfig.cpp`, `ZOnlineVersionConfig::Fetch`, `ZOnlineVersionConfig::SetData`)
- **Статус**: `stub` (ожидается реальный запрос и проверка парсинга)
- **Подтверждённые ключи**:
  - `Versions`
  - `GAME_VER` (default в клиенте: `6.19.0`)
  - `SERVER_VER.Configuration.Url`
  - `SERVER_VER.Authentication.AuthenticationHost`
  - `SERVER_VER.Authentication.AuthenticationServicePathDev`
  - `SERVER_VER.Authentication.AuthenticationServicePathSteam`
  - `SERVER_VER.Authentication.UserChannelServicePath`
  - `SERVER_VER.Resources.ResourcesServicePath`
  - `SERVER_VER.Metrics.MetricsServerHost`
  - `SERVER_VER.Metrics.MetricsServerServicePath`
- **TODO/ASSUMPTION**: точная вложенность `Versions` (массив vs словарь, имена полей версии/имени конфига) должна быть подтверждена либо декомпиляцией `ZOnlineVersionConfig::SetData`, либо реакцией клиента на `seed/onlineversionconfig.json`.

## 2. Известные пути сервисов (из строк `game.online.dll` и `game.metrics.dll`)
| Путь | Источник | Назначение | Статус |
|---|---|---|---|
| `authentication/api/dev` | `game.online.dll` | Dev-аутентификация | `discovered` |
| `authentication/api/steam` | `game.online.dll` | Steam-аутентификация | `discovered` |
| `authentication/api/userchannel` | `game.online.dll` | User channel / сессия | `discovered` |
| `contracts/api/events` | `game.online.dll` | События контрактов | `discovered` |
| `contracts/services` | `game.online.dll` | Сервис контрактов | `discovered` |
| `resources/api/file/{0]` | `game.online.dll` | Ресурсы/файлы (fallback `http://10.118.6.158:80/resources/api/file/{0]`) | `discovered` |
| `/profiles/page/` | `game.online.dll` | Страницы профиля | `discovered` |
| `metrics/api/data` | `game.metrics.dll` | Метрики/телеметрия | `discovered` |
