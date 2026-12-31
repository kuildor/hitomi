# PATCHES — Изменения в клиенте / конфигах

Оригинал `engine.ini` сохранён в `backups/engine.ini.orig`, оригинал `game.ui.dll` — в `backups/game.ui.dll.orig`. `.pc_package` не изменялись.

## Изменение #1 — `<build-dir>/engine.ini`
- **Бэкап**: `backups/engine.ini.orig`
- **Откат**: `cp backups/engine.ini.orig ../engine.ini`
- **Назначение**:
  - `SkipSteamAuthentication=true` — обход проверки клиента платформы для локального dev-входа.
  - `DontUsePCControls=false` — активация расширенного KBM-маппинга (`0x180d99e70`).
  - `DisableDebugKeys=0` — разрешение дебаг-клавиш (`runtime.input.dll`, `runtime.render.dll`).
  - `ExternalBuild=0` — включение скрытых во внешних сборках элементов UI (в т. ч. `DEBUG OPTIONS` в меню паузы: `m_bDisableInExternalBuilds` / `m_bIsVisibleInExternalBuild`).
  - `MaxFPS 144`, `EnableFPSLimiter 0`, `UI_EnableMouseEvents 1` — лимит кадров и события мыши в UI.
  - `online_VersionConfigResource http://127.0.0.1:8080/files/onlineversionconfig.json`, `online_debug 1`, `HttpDebugTrace 1` — перенаправление конфигурации на локальный mock-сервер и трассировка HTTP.

## Изменение #2 — `<build-dir>/game.ui.dll` (опциональный HUD-баннер)
- **Скрипт**: `tools/patch_hud_banner.py`
- **Бэкап**: `backups/game.ui.dll.orig` (SHA-256: `8abbf7f2f0740104956252015f9b8e36a9f589eaf07cf5ac29fea2c2a7c8a591`)
- **Пропатченная копия**: SHA-256 `1bbef7ae6d353e78abb27cc44d20a448ff5cbaef2ca81b40407265bddd8979ff`
- **Откат**: `python3 tools/patch_hud_banner.py --dll ../game.ui.dll --revert`
- **Изменённые диапазоны**:
  - Код: VA `0x1800529fe..0x180052a49` (file `0x51dfe..0x51e49`, 75 байт) — вместо сборки `"Session ID: " + ZOnlineManager::GetSessionId()` формирует статический `ZString` (`0x80000019`) с указателем на `github.com/kuildor/hitomi` и переходит к `0x180052a49`. Сетевой `SessionId` и события не затрагиваются.
  - Строка: VA `0x1801dadd0..0x1801dadea` (file `0x1d9bd0..0x1d9bea`, 26 байт в хвосте секции `.rdata`).
  - PE-заголовок `.rdata`: `VirtualSize` `0x54dc7` → `0x54dea` (внутри `SizeOfRawData` `0x54e00`).
