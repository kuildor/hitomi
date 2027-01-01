# PROGRESS — Local Mock Backend

## Фаза 0: Разведка окружения — ✅ Выполнено
- Проинспектированы `<build-dir>/` (106 DLL, 99 PDB, `engine.ini`, `gameinfo.txt`, `version.txt`, `steam_appid.txt`, `.pc_package` 6.3 GB).
- Клиент запускается под **Wine** на Linux-хосте.

## Фаза 1: Индексация и инструменты — ✅ Выполнено
- [extract_strings.py](../tools/extract_strings.py) → `catalog/` (отчёты по строкам/сценам).
- [extract_pc_package.py](../tools/extract_pc_package.py) — read-only экстрактор `GKPR` (RPKG v1) `.pc_package`.
- [pkg_viewer.py](../tools/pkg_viewer.py) — read-only PySide6 GUI-просмотрщик `.pc_package` на лету (опционально `ffmpeg`/`ffprobe`/`ffplay` для `GFXV`).
- [disasm_annotated.py](../tools/disasm_annotated.py) и [dump_abc_tiles.py](../tools/dump_abc_tiles.py).
- [patch_hud_banner.py](../tools/patch_hud_banner.py) — опциональный локальный патчер HUD-баннера в `game.ui.dll` (см. `PATCHES.md`).

## Фаза 2: Перенаправление трафика и catch-all логгер — ✅ Выполнено
- Бэкап `engine.ini` → `backups/engine.ini.orig`.
- В `engine.ini` добавлены `SkipSteamAuthentication=true`, `DontUsePCControls=false`, `DisableDebugKeys=0`, `ExternalBuild=0`, `online_VersionConfigResource http://127.0.0.1:8080/files/onlineversionconfig.json`, `online_debug 1`, `HttpDebugTrace 1`.
- Сервер `server/main.py` работает в режимах `logger` и `mock` с горячей перезагрузкой `seed/*.json` и логированием в `logs/requests.jsonl`.

## Фаза 3: Полный цикл миссии и UI (Jan 2015, `6.19.0`) — ✅ Работает
- `GET /files/onlineversionconfig.json` → `seed/onlineversionconfig.json` (`Versions` — массив, профиль `"secondlive"` `6.19.0`).
- `GET /authentication/api/dev/Init`, `GET /resources/api/file/onlineconfig` (`BlobSignatureRenewalMinutes: 0.0`), `POST .../RenewBlobSignature` (`blobsig: ""`).
- `ProfileService`: `ResolvePlatformId`, `CreateProfile`, `GetProfile`, `UpdateProfileWithRef`, `UpdateExtensions`.
- `EventsService`: `SaveAndSynchronizeEvents`, `SaveEvents` → статистика миссий и атомарная персистентность в `logs/sessions.json`.
- `GamePersistentDataService`, `ChallengesService`, `MessageCenterService`, `metrics/api/data` — рабочие заглушки/сиды.
- Динамический хаб (`seed/page_hub.json` + `_build_hub_page`):
  - убран цикл `HOME`, добавлена кнопка `BACK`, заменён сырой `$loc UI_BUTTON_PROMPTS_ACTION_BACK` на `"BACK"`;
  - убраны `actions` с родительских узлов `PARIS` и `SAPIENZA`, исправлены карточки брифинга для всех 7 контрактов (`0200`, `0201`, `0600`, `0203`–`0206`);
  - добавлена полупрозрачная подложка `GET /ui/panel_bg.png` (`540×76`) под описание (`row: 2`) и возвращён `menu3.BriefingObjectivesTile` (`row: 4`).
- `loadout`, запуск миссии, дебрифинг, `scoreoverview`, `scoredetails`, локальные лидерборды (`seed/leaderboard_entries.json` + история сессий) — работают.
- Для Coastal Town (`0600`) работает цель уничтожения вируса и `FailedEvent: SilvioEscaped`.
- Проверена активация Point Shooting (`ShootingBallet`): требуется `m_bPointShootingAllowed = 1` на оружии и удержание `RB` (`eHGS_InstinctModeActive`). В `seed/page_loadout.json` (`SLOT: PRIMARY`) добавлены все 8 стволов билда с `m_bPointShootingAllowed = 1`.
- Опциональное извлечение `static/images/ui/grid_assembled.png` (`00DC2B2ABEFD1481.GFXI`) при первом старте через `server/assets.py` (с выбором пользователя, `HITOMI_PKG`, `HITOMI_EXTRACT_ASSETS` и фоллбэком на `_DARK_BG_PNG`).

## В работе / открытые задачи
- Визуально подтвердить финальную вёрстку брифинга в хабе (`menu3.BriefingObjectivesTile` на `row: 4`).
- Прогнать в Wine контракты `0204` (`VIPER`), `0205` (`COPPERHEAD`), `0206` (`MEERKAT`).
- Черновые правки под более поздний билд (`"default"` / `6.27.8` в `seed/onlineversionconfig.json` и `POST /oauth/token` в `server/main.py`) — на паузе.
- Мелкий известный 404: `GET /static/images/locations/worldmap.jpg` на дебрифинге (файла нет в `GFXI`).
- По желанию: сборка standalone-пакетов (Linux/Windows).
