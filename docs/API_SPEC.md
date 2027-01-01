# API_SPEC — Local Mock Backend (Jan 2015 Dev Build)

Эндпоинты и ключи ниже подтверждены логами клиента, декомпиляцией локальных DLL и/или живыми проверками в Wine. Черновые/незавершённые пункты явно помечены `WIP`.

## 1. Version Config & Auth
| Метод и путь | Источник | Статус | Примечания |
|---|---|---|---|
| `GET /files/onlineversionconfig.json` | `seed/onlineversionconfig.json` | `working` | `Versions` — JSON-массив. Профиль `"secondlive"` (`GAME_VER: "6.19.0"`) рабочий; профиль `"default"` (`"6.27.8"`, `GlobalAuthentication`) — `WIP`. |
| `GET .../authentication/api/dev/Init` | `seed/auth_dev_init.json` | `working` | `result`, `token`, `bloburl` (`http://127.0.0.1:8080/static/`), `blobsig: ""`, `blobsigduration`. Пустой `blobsig` обязателен: клиент конкатенирует его к путям `/static/...`. |
| `POST .../oauth/token` | `server/main.py` | `WIP` | Заглушка bearer-токена для более позднего билда. |
| `GET .../resources/api/file/onlineconfig` | `seed/onlineconfig.json` | `working` | Плоские ключи; `Online.BlobSignatureRenewalMinutes: 0.0` и `CooldownSeconds: 86400.0` убирают спам `RenewBlobSignature`. |
| `POST .../AuthenticationService/RenewBlobSignature` | `seed/blob_signature.json` | `working` | Возвращает `bloburl`, `blobsig: ""`, `blobsigduration`. |

## 2. Profile, Events & Persistent Data
| Метод и путь | Источник | Статус | Примечания |
|---|---|---|---|
| `POST .../ProfileService/ResolvePlatformId` | `seed/profile.json` | `working` | Ожидается полный объект профиля (не строка с ID). |
| `POST .../ProfileService/CreateProfile` | `seed/profile.json` | `working` | Возвращает тот же профиль. |
| `POST .../ProfileService/GetProfile` | `seed/profile.json` | `working` | Возвращает тот же профиль. |
| `POST .../ProfileService/UpdateProfileWithRef` | in-memory | `working` | Обновляет профиль в памяти (не персистится на диск). |
| `POST .../ProfileService/UpdateExtensions` | `{}` | `working` | Подтверждает обновление расширений профиля. |
| `POST .../EventsService/SaveAndSynchronizeEvents` | `[]` | `working` | Парсит события (`Kill`, `Witnesses`, `ShotsFired`, `ShotsHit`, `Trespassing`, `DisguiseBlown`, `SecuritySystemRecorder`, `IntelUnlocked`, `ContractSessionTick`, `ExitInventory`, `ContractEnd`) и атомарно сохраняет `logs/sessions.json`. |
| `POST .../EventsService/SaveEvents` | `[]` | `working` | Аналогично записывает события в `logs/sessions.json`. |
| `POST .../GamePersistentDataService/GetData` | `{}` | `working` | Постоянные UI-флаги. |
| `POST .../GamePersistentDataService/SaveData` | `{}` | `working` | Заглушка записи постоянных UI-флагов. |

## 3. Contracts, Leaderboards, Challenges & Messages
| Метод и путь | Источник | Статус | Примечания |
|---|---|---|---|
| `POST .../ContractsService/Get` | `seed/contract_default.json` / `seed/contracts.json` | `working` | `Data.Objectives[].Id` обязан быть числовым (`int`/`double`). Поддерживается `FailedEvent` (в т. ч. `SilvioEscaped` на `0600`). |
| `POST .../ContractsService/GetLeaderboard` | `seed/leaderboard_entries.json` + `logs/sessions.json` | `working` | Объединяет статические заготовки с сохранёнными прохождениями. |
| `POST .../ChallengesService/GetAssociatedChallenges` | `[]` | `working` | Пустой список. |
| `POST .../ChallengesService/GetAssociatedChallengesIds` | `[]` | `working` | Пустой список. |
| `POST .../ChallengesService/GetProgression` | `[]` | `working` | Пустой список. |
| `POST .../ChallengesService/GetProgressionList` | `[]` | `working` | Пустой список. |
| `POST .../MessageCenterService/GetPlayNextCampaignItem` | `seed/next_campaign_item.json` | `working` | Также обрабатывается `GetPlayNextSecretWarItem`. |
| `POST .../metrics/api/data` | `{}` | `working` | Поглощает телеметрию клиента. |

## 4. UI Pages & Static Assets
| Метод и путь | Источник | Статус | Примечания |
|---|---|---|---|
| `GET /_health` | built-in | `working` | Статус, режим, путь к логу. |
| `GET /profiles/page/hub` | `seed/page_hub.json` + `_build_hub_page()` | `working` | Вставляет `menu3.ImageElement` (`540×76`, `/ui/panel_bg.png`) перед каждым `menu3.TextboxElement` на карточках брифинга. |
| `GET /profiles/page/loadout` | `seed/page_loadout.json` + `_build_loadout_page()` | `working` | Подставляет заголовок/брифинг/маскировки/входы под выбранный контракт; в `SLOT: PRIMARY` выведены все 8 стволов с `m_bPointShootingAllowed = 1`. |
| `GET /profiles/page/scoreoverview` | `_build_score_overview()` | `working` | Итоговый экран счёта по `contractSessionId`. |
| `GET /profiles/page/scoredetails` | `_build_score_details_page()` | `working` | Детализация счёта; кнопка `"BACK"`. |
| `GET /profiles/page/leaderboards` | `_build_leaderboards_page()` | `working` | Таблица лидеров; кнопка `"BACK"`. |
| `GET /profiles/page/{page_name}` | `seed/page_{page_name}.json` | `working` | `profileindicator`, `debriefing`, `messagecenter` и др. |
| `GET /ui/dark_bg.png` | generated PNG | `working` | 1920×1080 однотонный тёмный фоллбэк. |
| `GET /ui/panel_bg.png` | generated PNG | `working` | 540×76 полупрозрачная тёмная подложка (`rgba(12, 12, 12, 195)`). |
| `GET /static/images/ui/grid_assembled.png` | `static/` или `_DARK_BG_PNG` | `working` | Регистрируется до `app.mount("/static")`; при отсутствии файла отдаёт `_DARK_BG_PNG`. Может извлекаться при первом старте (`server/assets.py`). |
| `GET /static/*` | `static/` | `working` | `phonehelp/boot.json`, `phonehelp/gate.json`, `surveyconfig.json`. (`worldmap.jpg` в архиве отсутствует → 404.) |

## 5. Известные неиспользуемые пути (из строк `game.online.dll`)
- `authentication/api/steam`
- `contracts/api/events`
- `contracts/services`
