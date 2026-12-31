# PROGRESS — Local Mock Backend

## Фаза 0: Разведка окружения — ✅ Выполнено
- Проинспектированы `<build-dir>/` (106 DLL, 99 PDB, `engine.ini`, `gameinfo.txt`, `version.txt`, `steam_appid.txt`, `.pc_package` 6.3 GB).
- Отдельных `DUMP_DIR` (QuickBMS) и `RE_DIR` (Ghidra/IDA) нет.
- Клиент запускается под **Wine** на Linux-хосте.

## Фаза 1: Индексация (без QuickBMS-дампа) — ✅ Базовая версия выполнена
- [extract_strings.py](../tools/extract_strings.py)
- `catalog/strings_report.json`, `catalog/STRINGS_SUMMARY.md`, `catalog/index.json`, `catalog/SUMMARY.md`.

## Фаза 2: Перенаправление трафика и catch-all логгер — ✅ Выполнено
- Бэкап `engine.ini` → `backups/engine.ini.orig`.
- В `engine.ini` добавлены `SkipSteamAuthentication=true`, `online_VersionConfigResource http://127.0.0.1:8080/files/onlineversionconfig.json`, `online_debug 1`, `HttpDebugTrace 1`.
- Создан `.venv/` с `fastapi`, `uvicorn`, `pydantic`.
- Сервер `server/main.py` работает в режимах `logger` и `mock` с горячей перезагрузкой `seed/*.json` и логированием в `logs/requests.jsonl`.

## Фаза 3: Итеративная реконструкция API — 🟡 В работе (дошли до главного меню аэропорта!)
Проверенные и работающие этапы:
1. `GET /files/onlineversionconfig.json` → `seed/onlineversionconfig.json` (`Versions` — массив с `Name: "secondlive"`, `GAME_VER: "6.19.0"`, `SERVER_VER.*`) — ✅
2. `GET /authentication/api/dev/Init?userid=steamuser` → `seed/auth_dev_init.json` (`result: true`, `token`, `bloburl`, `blobsig`, `blobsigduration`) — ✅
3. `GET /resources/api/file/onlineconfig` → `seed/onlineconfig.json` (плоские ключи `Online.BlobSignatureRenewalMinutes: 0.0`, `Online.BlobSignatureRenewalCooldownSeconds: 86400.0`) — ⏳ проверить остановку спама
4. `POST /authentication/api/userchannel/ProfileService/ResolvePlatformId` → возвращает полный JSON `seed/profile.json` (`Name: "Hitomi"`) — ✅
5. `POST /authentication/api/userchannel/ProfileService/GetProfile` → `seed/profile.json` — ✅
6. `POST /authentication/api/userchannel/ProfileService/UpdateExtensions` → `{}` — ✅
7. `POST /authentication/api/userchannel/AuthenticationService/RenewBlobSignature` → `seed/blob_signature.json` — ✅ (ранее краш без `blobsigduration`/`blobsig`/`bloburl`; сейчас тестируем фикс спама)
8. `POST /authentication/api/userchannel/EventsService/SaveAndSynchronizeEvents` и `SaveEvents` → `[]` — ✅
9. `POST /authentication/api/userchannel/GamePersistentDataService/GetData` и `SaveData` → `{}` — ✅
10. `GET /static/phonehelp/boot.json` и `gate.json` → `{}` — ✅
11. `GET /profiles/page/profileindicator` → `seed/page_profileindicator.json` (`data: {playername: "Hitomi", rank: "SILENT ASSASSIN", rating: 5}`) — ⏳ проверить отображение
12. `GET /profiles/page/hub?gatemode=agent47` → `seed/page_hub.json` (отрисовал заголовок без вылетов!) — 🟡 нужно добавить рабочую плитку миссии `_Scene_FashionShowHit_01.entity` (папка `permalinks` + `controller: "page"` ранее вызвали краш, откатано).

## Следующие задачи
1. Проверить в игре, прекратился ли спам `RenewBlobSignature` и отобразилось ли имя `Hitomi` в правом нижнем углу.
2. Подобрать валидную структуру плитки миссии для `seed/page_hub.json` (через разбор `game.ui.dll`: `ParsePermalinks`, `CreateNode`, `StartContract`, `loadout_start-contract`).
3. Подключить карточку/брифинг и запуск первой сцены `assembly:/_PRO/Scenes/Missions/Paris/_Scene_FashionShowHit_01.entity`.
4. Обновить `docs/API_SPEC.md` и `docs/PATCHES.md` финальными данными, добавить `README.md`.
