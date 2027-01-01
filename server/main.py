"""FastAPI server supporting logger and mock modes."""

from __future__ import annotations

import copy
import json
import os
import re
import struct
import zlib
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .assets import ensure_assets_on_startup
from .config import LOGS_DIR, REQUESTS_LOG, SEED_DIR, SERVER_MODE, SESSIONS_LOG, STATIC_DIR
from .schemas import LoggedRequest


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_assets_on_startup()
    yield


app = FastAPI(title="Hitomi Local Mock Backend", version="0.1.0", lifespan=lifespan)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
SEED_DIR.mkdir(parents=True, exist_ok=True)

_GRID_BG_PATH = STATIC_DIR / "images" / "ui" / "grid_assembled.png"


@app.get("/static/images/ui/grid_assembled.png")
async def grid_assembled_bg() -> Response:
    if _GRID_BG_PATH.is_file():
        return FileResponse(path=_GRID_BG_PATH, media_type="image/png")
    return Response(content=_DARK_BG_PNG, media_type="image/png")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_SESSION_STATS: dict[str, dict[str, Any]] = {}
_LAST_SESSION_ID: str = ""
_PROFILE_STATE: dict[str, Any] | None = None
_EMPTY_JSON_VAL_RE = re.compile(r":\s*(?=[,}\]])")


def _make_solid_png(width: int = 1920, height: int = 1080, rgb: tuple[int, int, int] = (10, 10, 10)) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")


def _make_panel_png(
    width: int = 540,
    height: int = 76,
    rgba: tuple[int, int, int, int] = (12, 12, 12, 195),
) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgba) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")


_DARK_BG_PNG: bytes = _make_solid_png()
_PANEL_BG_PNG: bytes = _make_panel_png()


def _build_hub_page(panel_bg_url: str) -> dict[str, Any] | None:
    page = _load_seed_json("page_hub.json")
    if not isinstance(page, dict):
        return None
    body_children = page.get("body", {}).get("children", [])
    for group in body_children[1:]:
        if not isinstance(group, dict):
            continue
        children = group.get("children")
        if not isinstance(children, list):
            continue
        new_children: list[dict[str, Any]] = []
        for child in children:
            if isinstance(child, dict) and child.get("view") == "menu3.TextboxElement":
                new_children.append(
                    {
                        "view": "menu3.ImageElement",
                        "row": child.get("row", 2),
                        "col": child.get("col", 0),
                        "data": {
                            "url": panel_bg_url,
                            "width": 540,
                            "height": 76,
                        },
                    }
                )
            new_children.append(child)
        group["children"] = new_children
    return page


def _new_stats() -> dict[str, Any]:
    return {
        "contract_id": "",
        "kills": 0,
        "witnesses": set(),
        "shots_fired": 0,
        "shots_hit": 0,
        "trespassing": 0,
        "disguise_blown": 0,
        "security_recorder": 0,
        "intel": 0,
        "time_sec": 0.0,
        "min_ts": None,
        "max_ts": None,
        "exit_items": 0,
        "completed": False,
    }


def _serialize_stats(st: dict[str, Any]) -> dict[str, Any]:
    out = dict(st)
    out["witnesses"] = sorted(str(x) for x in st.get("witnesses", set()))
    return out


def _deserialize_stats(raw: dict[str, Any]) -> dict[str, Any]:
    st = _new_stats()
    st["contract_id"] = str(raw.get("contract_id") or "")
    for int_key in (
        "kills",
        "shots_fired",
        "shots_hit",
        "trespassing",
        "disguise_blown",
        "security_recorder",
        "intel",
        "exit_items",
    ):
        val = raw.get(int_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            st[int_key] = int(val)
    witnesses = raw.get("witnesses")
    if isinstance(witnesses, list):
        st["witnesses"] = {str(x) for x in witnesses}
    time_sec = raw.get("time_sec")
    if isinstance(time_sec, (int, float)) and not isinstance(time_sec, bool):
        st["time_sec"] = float(time_sec)
    for ts_key in ("min_ts", "max_ts"):
        val = raw.get(ts_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            st[ts_key] = val
    st["completed"] = bool(raw.get("completed", False))
    return st


def _load_sessions() -> None:
    global _LAST_SESSION_ID
    if not SESSIONS_LOG.is_file():
        return
    try:
        payload = json.loads(SESSIONS_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[sessions] ERROR reading {SESSIONS_LOG}: {exc}")
        return
    if not isinstance(payload, dict):
        return
    raw_sessions = payload.get("sessions")
    if isinstance(raw_sessions, dict):
        for sid, raw_st in raw_sessions.items():
            if isinstance(sid, str) and sid and isinstance(raw_st, dict):
                _SESSION_STATS[sid] = _deserialize_stats(raw_st)
    last_sid = payload.get("last_session_id")
    if isinstance(last_sid, str) and last_sid:
        _LAST_SESSION_ID = last_sid


def _save_sessions() -> None:
    payload = {
        "last_session_id": _LAST_SESSION_ID,
        "sessions": {sid: _serialize_stats(st) for sid, st in _SESSION_STATS.items()},
    }
    tmp_path = SESSIONS_LOG.with_suffix(".json.tmp")
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_path, SESSIONS_LOG)
    except OSError as exc:
        print(f"[sessions] ERROR writing {SESSIONS_LOG}: {exc}")


_load_sessions()


def _record_events(body_bytes: bytes) -> None:
    global _LAST_SESSION_ID
    if not body_bytes:
        return
    raw_text = body_bytes.decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        try:
            payload = json.loads(_EMPTY_JSON_VAL_RE.sub(":null", raw_text))
        except json.JSONDecodeError:
            return
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, list):
        return
    dirty = False
    for ev in values:
        if not isinstance(ev, dict):
            continue
        sid = str(ev.get("ContractSessionId") or "")
        if not sid:
            continue
        dirty = True
        _LAST_SESSION_ID = sid
        st = _SESSION_STATS.setdefault(sid, _new_stats())
        cid = str(ev.get("ContractId") or "")
        if cid:
            st["contract_id"] = cid
        ts = ev.get("Timestamp")
        if isinstance(ts, (int, float)):
            st["min_ts"] = ts if st["min_ts"] is None else min(st["min_ts"], ts)
            st["max_ts"] = ts if st["max_ts"] is None else max(st["max_ts"], ts)
        name = ev.get("Name")
        val = ev.get("Value")
        if name == "Kill":
            st["kills"] += 1
        elif name == "Witnesses" and isinstance(val, list):
            for npc_id in val:
                st["witnesses"].add(str(npc_id))
        elif name == "ShotsFired":
            if isinstance(val, list):
                st["shots_fired"] += sum(int(x.get("Count", 1)) for x in val if isinstance(x, dict)) or len(val)
            else:
                st["shots_fired"] += 1
        elif name == "ShotsHit":
            if isinstance(val, list):
                st["shots_hit"] += sum(int(x.get("Count", 1)) for x in val if isinstance(x, dict)) or len(val)
            else:
                st["shots_hit"] += 1
        elif name == "Trespassing":
            st["trespassing"] += 1
        elif name == "DisguiseBlown":
            st["disguise_blown"] += 1
        elif name == "SecuritySystemRecorder":
            st["security_recorder"] += 1
        elif name == "IntelUnlocked":
            st["intel"] += 1
        elif name == "ContractSessionTick" and isinstance(val, (int, float)):
            st["time_sec"] = max(st["time_sec"], float(val))
        elif name == "ExitInventory" and isinstance(val, list):
            st["exit_items"] = len(val)
        elif name == "ContractEnd":
            st["completed"] = True
    if dirty:
        _save_sessions()


def _classify_rating(
    kills: int,
    witnesses: int,
    shots_fired: int,
    shots_hit: int,
    trespassing: int,
    disguise_blown: int,
) -> tuple[str, str]:
    """Map session stats to client ERatingTitle / ERatingCategory names.

    TODO/ASSUMPTION: exact thresholds lived server-side and are not in the client.
    """
    if witnesses == 0 and trespassing == 0 and disguise_blown == 0:
        if shots_fired <= kills and shots_hit == shots_fired:
            return "PERFECT ASSASSIN", "Flawless"
        return "SILENT ASSASSIN", "Flawless"
    if disguise_blown == 0 and witnesses <= 2:
        return "CHAMELEON", "Cunning"
    if disguise_blown == 0 and witnesses <= 10:
        return "TRICKSTER", "Cunning"
    if kills > 5:
        return "ERASER", "Violence"
    if witnesses > 15:
        return "EXHIBITIONIST", "Noise"
    return "GLORY BLAZER", "Violence"


def _normalize_seed_entry(raw: dict[str, Any]) -> dict[str, Any]:
    elapsed_sec = int(raw.get("elapsed_sec") or 0)
    mins, secs = divmod(max(0, elapsed_sec), 60)
    elapsed = str(raw.get("elapsed") or f"{mins:02d}:{secs:02d}")
    kills = int(raw.get("kills") or 0)
    witnesses = int(raw.get("witnesses") or 0)
    shots_fired = int(raw.get("shots_fired") or 0)
    shots_hit = int(raw.get("shots_hit") or 0)
    trespassing = int(raw.get("trespassing") or 0)
    disguise_blown = int(raw.get("disguise_blown") or 0)
    auto_rating, auto_cat = _classify_rating(
        kills, witnesses, shots_fired, shots_hit, trespassing, disguise_blown
    )
    return {
        "session_id": str(raw.get("session_id") or "seed"),
        "contract_id": str(raw.get("contract_id") or ""),
        "player_id": str(raw.get("player_id") or ""),
        "player_name": str(raw.get("player_name") or "Player"),
        "elapsed": elapsed,
        "elapsed_sec": elapsed_sec,
        "kills": kills,
        "witnesses": witnesses,
        "shots_fired": shots_fired,
        "shots_hit": shots_hit,
        "trespassing": trespassing,
        "disguise_blown": disguise_blown,
        "intel": int(raw.get("intel") or 0),
        "exit_items": int(raw.get("exit_items") or 0),
        "score": int(raw.get("score") or 0),
        "rating": str(raw.get("rating") or auto_rating),
        "category": str(raw.get("category") or auto_cat),
    }


def _load_leaderboard_seed_entries(contract_id: str = "") -> list[dict[str, Any]]:
    raw = _load_seed_json("leaderboard_entries.json")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        entry = _normalize_seed_entry(item)
        if contract_id and entry["contract_id"] and entry["contract_id"] != contract_id:
            continue
        out.append(entry)
    return out


def _summarize_session(session_id: str) -> dict[str, Any]:
    sid = session_id or _LAST_SESSION_ID
    st = _SESSION_STATS.get(sid)
    if st is None:
        for entry in _load_leaderboard_seed_entries():
            if entry["session_id"] == sid:
                return entry
        return {
            "session_id": sid or "none",
            "contract_id": "",
            "player_id": "",
            "player_name": "",
            "elapsed": "N/A",
            "elapsed_sec": 0,
            "kills": 0,
            "witnesses": 0,
            "shots_fired": 0,
            "shots_hit": 0,
            "trespassing": 0,
            "disguise_blown": 0,
            "intel": 0,
            "exit_items": 0,
            "score": 0,
            "rating": "UNRECORDED",
            "category": "Invalid",
        }
    elapsed = st["time_sec"]
    if elapsed <= 0 and st["min_ts"] is not None and st["max_ts"] is not None:
        elapsed = max(0.0, float(st["max_ts"] - st["min_ts"]))
    mins, secs = divmod(int(elapsed), 60)
    witnesses = len(st["witnesses"])
    penalty = min(50000, witnesses * 500) + st["trespassing"] * 1000 + st["disguise_blown"] * 5000
    score = max(0, 100000 - penalty + st["kills"] * 10000 - int(elapsed) * 10)
    rating, category = _classify_rating(
        st["kills"],
        witnesses,
        st["shots_fired"],
        st["shots_hit"],
        st["trespassing"],
        st["disguise_blown"],
    )
    profile = _PROFILE_STATE or _load_seed_json("profile.json") or {}
    return {
        "session_id": sid,
        "contract_id": st.get("contract_id", ""),
        "player_id": str(profile.get("Id") or ""),
        "player_name": str(profile.get("Name") or "Hitomi"),
        "elapsed": f"{mins:02d}:{secs:02d}",
        "elapsed_sec": int(elapsed),
        "kills": st["kills"],
        "witnesses": witnesses,
        "shots_fired": st["shots_fired"],
        "shots_hit": st["shots_hit"],
        "trespassing": st["trespassing"],
        "disguise_blown": st["disguise_blown"],
        "intel": st["intel"],
        "exit_items": st["exit_items"],
        "score": score,
        "rating": rating,
        "category": category,
    }


def _build_score_overview(session_id: str) -> dict[str, Any]:
    s = _summarize_session(session_id)
    rating_label = f"{s['rating']} ({s['category']})" if s.get("category") else s["rating"]
    summary_text = (
        f"RATING: {rating_label}   |   SCORE: {s['score']}   |   TIME: {s['elapsed']}\n"
        f"Kills: {s['kills']}   |   Witnesses: {s['witnesses']}   |   "
        f"Disguise Blown: {s['disguise_blown']}\n"
        f"Shots: {s['shots_hit']}/{s['shots_fired']}   |   Trespassing: {s['trespassing']}   |   "
        f"Intel: {s['intel']}   |   Exit Items: {s['exit_items']}"
    )
    return {
        "template": {
            "controller": "group",
            "selectable": False,
            "col": 0,
            "children": [
                {
                    "controller": "group",
                    "view": "menu3.BriefingHeaderTile",
                    "data": {
                        "name": f"SCORE: {s['score']}",
                        "creator": f"{rating_label}  |  TIME {s['elapsed']}",
                    },
                },
                {
                    "controller": "group",
                    "view": "menu3.TextboxElement",
                    "row": 2,
                    "col": 0,
                    "data": {
                        "text": summary_text,
                        "size": 20,
                        "width": 620,
                        "color": "ededed",
                    },
                },
            ],
        },
        "data": {},
    }


def _next_contract_id(default: str = "00000000-0000-0000-0000-000000000200") -> str:
    nxt = _load_seed_json("next_campaign_item.json")
    if isinstance(nxt, dict):
        props = nxt.get("Properties")
        if isinstance(props, dict) and props.get("ContractId"):
            return str(props["ContractId"])
    return default


def _build_back_action(
    target_page: str,
    contract_id: str,
    session_id: str = "",
) -> dict[str, Any]:
    cid = contract_id or "00000000-0000-0000-0000-000000000200"
    sid = session_id or _LAST_SESSION_ID
    if target_page == "leaderboards":
        return {
            "link": {
                "page": "leaderboards",
                "addtohistory": False,
                "args": {
                    "url": "leaderboards",
                    "args": {"contractid": cid},
                    "gatemode": "agent47",
                    "contractid": cid,
                },
            }
        }
    return {
        "link": {
            "page": "debriefing",
            "addtohistory": False,
            "args": {
                "gatemode": "agent47",
                "contractid": cid,
                "contractsessionid": sid,
                "nextcontractid": _next_contract_id(cid),
            },
        }
    }


def _build_score_details_page(
    session_id: str,
    bg_url: str = "",
    contract_id: str = "",
    from_page: str = "",
) -> dict[str, Any]:
    s = _summarize_session(session_id)
    cid = contract_id or s.get("contract_id") or "00000000-0000-0000-0000-000000000200"
    back_target = "leaderboards" if from_page == "leaderboards" else "debriefing"
    rating_label = f"{s['rating']} ({s['category']})" if s.get("category") else s["rating"]
    player_line = f"Player: {s['player_name']}\n" if s.get("player_name") else ""
    details_text = (
        f"Session: {s['session_id']}\n"
        f"{player_line}\n"
        f"Rating: {rating_label}\n"
        f"Estimated Score (local): {s['score']}\n"
        f"Elapsed Time: {s['elapsed']}\n"
        f"Kills Recorded: {s['kills']}\n"
        f"Unique Witnesses: {s['witnesses']}\n"
        f"Shots Hit / Fired: {s['shots_hit']} / {s['shots_fired']}\n"
        f"Trespassing Events: {s['trespassing']}\n"
        f"Disguise Blown Events: {s['disguise_blown']}\n"
        f"Intel Unlocked Events: {s['intel']}\n"
        f"Items on Exit: {s['exit_items']}"
    )
    return {
        "title": "SCORE DETAILS",
        "background": {"url": bg_url},
        "buttons": [
            {
                "actiontype": "cancel",
                "actionlabel": "BACK",
            }
        ],
        "body": {
            "controller": "group",
            "children": [
                {
                    "controller": "list",
                    "view": "menu3.MenuElementRoot",
                    "children": [
                        {
                            "view": "menu3.MenuElement",
                            "selectable": True,
                            "pressable": True,
                            "data": {"name": "BACK"},
                            "actions": {
                                "accept": _build_back_action(back_target, cid, s["session_id"]),
                            },
                        },
                        {
                            "view": "menu3.MenuElement",
                            "data": {"name": "REPLAY MISSION"},
                            "actions": {
                                "accept": {
                                    "link": {
                                        "page": "loadout",
                                        "args": {
                                            "url": "loadout",
                                            "args": {
                                                "gatemode": "agent47",
                                                "contractid": cid,
                                            },
                                            "gatemode": "agent47",
                                            "contractid": cid,
                                        },
                                    }
                                }
                            },
                        },
                    ],
                },
                {
                    "controller": "group",
                    "selectable": False,
                    "col": 3,
                    "children": [
                        {
                            "controller": "group",
                            "view": "menu3.BriefingHeaderTile",
                            "data": {
                                "name": "SCORE DETAILS",
                                "creator": rating_label,
                            },
                        },
                        {
                            "controller": "group",
                            "view": "menu3.TextboxElement",
                            "row": 2,
                            "col": 0,
                            "data": {
                                "text": details_text,
                                "size": 19,
                                "width": 620,
                                "color": "ededed",
                            },
                        },
                    ],
                },
            ],
        },
    }


def _sorted_leaderboard_rows(contract_id: str = "") -> list[dict[str, Any]]:
    rows = []
    for sid, st in _SESSION_STATS.items():
        if contract_id and st.get("contract_id") and st["contract_id"] != contract_id:
            continue
        rows.append(_summarize_session(sid))
    rows.extend(_load_leaderboard_seed_entries(contract_id))
    rows.sort(key=lambda r: (-r["score"], r["elapsed_sec"]))
    return rows


def _build_leaderboard_api_rows(
    contract_id: str = "",
    low_rank: int = 0,
    high_rank: int = 9,
) -> list[dict[str, Any]]:
    rows = _sorted_leaderboard_rows(contract_id)
    start = max(0, int(low_rank))
    end = max(start, int(high_rank)) + 1
    out = []
    for idx, row in enumerate(rows[start:end], start + 1):
        out.append(
            {
                "Rank": idx,
                "Player": row.get("player_id", ""),
                "_UserName": row.get("player_name", "Player"),
                "Data": {
                    "Description": row["rating"],
                    "Score": float(row["score"]),
                    "ContractSessionId": row["session_id"],
                },
            }
        )
    return out


def _build_leaderboards_page(contract_id: str = "", bg_url: str = "") -> dict[str, Any]:
    profile = _PROFILE_STATE or _load_seed_json("profile.json") or {}
    fallback_name = str(profile.get("Name") or "Hitomi")
    rows = _sorted_leaderboard_rows(contract_id)
    list_children: list[dict[str, Any]] = [
        {
            "view": "menu3.BriefingHeaderTile",
            "selectable": False,
            "data": {
                "name": "LOCAL LEADERBOARDS",
                "creator": "SESSION HISTORY",
            },
        }
    ]
    if rows:
        for idx, row in enumerate(rows[:10], 1):
            list_children.append(
                {
                    "view": "menu3.LeaderboardElement",
                    "data": {
                        "rank": str(idx),
                        "player": row.get("player_name") or fallback_name,
                        "score": float(row["score"]),
                    },
                    "actions": {
                        "accept": {
                            "link": {
                                "page": "score_details",
                                "args": {
                                    "url": "scoredetails",
                                    "args": {
                                        "contractSessionId": row["session_id"],
                                        "contractId": contract_id
                                        or row.get("contract_id")
                                        or "00000000-0000-0000-0000-000000000200",
                                        "from": "leaderboards",
                                    },
                                    "gatemode": "agent47",
                                },
                            }
                        }
                    },
                }
            )
    else:
        list_children.append(
            {
                "view": "menu3.TextboxElement",
                "selectable": False,
                "data": {
                    "text": f"No local runs recorded yet for {fallback_name}.",
                    "size": 19,
                    "width": 650,
                    "color": "ededed",
                },
            }
        )
    return {
        "title": "LEADERBOARDS (LOCAL)",
        "background": {"url": bg_url},
        "buttons": [
            {
                "actiontype": "cancel",
                "actionlabel": "BACK",
            }
        ],
        "body": {
            "controller": "group",
            "children": [
                {
                    "controller": "list",
                    "view": "menu3.MenuElementRoot",
                    "children": [
                        {
                            "view": "menu3.MenuElement",
                            "selectable": True,
                            "pressable": True,
                            "data": {"name": "BACK"},
                            "actions": {
                                "accept": _build_back_action("debriefing", contract_id),
                            },
                        }
                    ],
                },
                {
                    "controller": "list",
                    "view": "menu3.containers.ListContainer",
                    "col": 3,
                    "children": list_children,
                },
            ],
        },
    }


def _load_seed_json(filename: str) -> Any | None:
    path: Path = SEED_DIR / filename
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[seed] ERROR parsing {path}: {exc}")
        return None


_COASTAL_DISGUISES: list[tuple[str, str, str]] = [
    ("d-it-bg", "Bodyguard", "TOKEN_OUTFIT_ITALY_BODYGUARD_MALE"),
    ("d-it-chef", "Chef", "TOKEN_OUTFIT_ITALY_CHEF_MALE"),
    ("d-it-waiter", "Waiter", "TOKEN_OUTFIT_ITALY_WAITER_MALE"),
    ("d-it-doc", "Doctor", "TOKEN_OUTFIT_ITALY_DOCTOR_MALE"),
    ("d-it-det", "Detective", "TOKEN_OUTFIT_ITALY_DETECTIVE_MALE"),
    ("d-it-lab", "Lab Technician", "TOKEN_OUTFIT_ITALY_LABTECHNICIAN_MALE"),
    ("d-it-bio", "Lab Biosuit", "TOKEN_OUTFIT_ITALY_LABBIOSUIT_MALE"),
    ("d-it-gard", "Gardener", "TOKEN_OUTFIT_ITALY_GARDENER_MALE"),
    ("d-it-plumb", "Plumber", "TOKEN_OUTFIT_ITALY_PLUMBER_MALE"),
    ("d-it-priest", "Priest", "TOKEN_OUTFIT_ITALY_PRIST_MALE"),
]

_COASTAL_ENTRANCES: list[tuple[str, str]] = [
    ("Main Entrance", "083a6cdd-668b-479a-9257-c3b10e0758d5"),
    ("Mansion", "1021798e-cec1-4b43-ba33-69b7d53da867"),
    ("Cafe", "3811b00d-65cc-4e8c-8885-bf13a712730d"),
    ("Cafe Tower", "4970aae5-e4c1-4d5c-a66a-0fc06616211b"),
    ("Main Entrance (Harbour)", "594366fe-ccfd-4da5-8374-9501c3616e99"),
    ("Ruins", "a72bd197-f996-4e3b-b494-11f62296a2b3"),
    ("Street", "c200b5c6-2c14-4602-b22d-3a67b9fb3e3b"),
    ("Harbour", "c27f76ca-ed71-4b2d-9b9d-693875df830c"),
]


_BRIEFING_VIDEO_CONTRACTS: frozenset[str] = frozenset(
    {
        "00000000-0000-0000-0000-000000000200",
        "00000000-0000-0000-0000-000000000600",
    }
)


def _get_contract(contract_id: str) -> dict[str, Any] | None:
    if contract_id:
        contracts = _load_seed_json("contracts.json")
        if isinstance(contracts, dict) and isinstance(contracts.get(contract_id), dict):
            return contracts[contract_id]
    data = _load_seed_json("contract_default.json")
    return data if isinstance(data, dict) else None


def _build_loadout_page(contract_id: str) -> dict[str, Any] | None:
    template = _load_seed_json("page_loadout.json")
    if not isinstance(template, dict):
        return None
    if not contract_id or contract_id == "00000000-0000-0000-0000-000000000200":
        return template
    contract = _get_contract(contract_id)
    if not contract:
        return template
    meta = contract.get("Metadata") if isinstance(contract.get("Metadata"), dict) else {}
    title = str(meta.get("Title") or "MISSION")
    scene_path = str(meta.get("ScenePath") or "")
    is_coastal = "/CoastalTown/" in scene_path
    location_label = "COASTAL TOWN" if is_coastal else "PARIS, FRANCE"

    page = copy.deepcopy(template)
    page["title"] = f"{title} - LOADOUT"
    body_children = page.get("body", {}).get("children", [])
    if len(body_children) > 1:
        right_children = body_children[1].get("children", [])
        if right_children and right_children[0].get("view") == "menu3.BriefingHeaderTile":
            right_children[0]["data"] = {"name": title, "creator": location_label}
    if body_children:
        menu_items = body_children[0].get("children", [])
        if contract_id not in _BRIEFING_VIDEO_CONTRACTS:
            menu_items = [
                item for item in menu_items if item.get("data", {}).get("name") != "WATCH BRIEFING"
            ]
            body_children[0]["children"] = menu_items
        for item in menu_items:
            name = item.get("data", {}).get("name")
            if name == "WATCH BRIEFING":
                link_args = item.get("actions", {}).get("accept", {}).get("link", {}).get("args", {})
                if isinstance(link_args, dict):
                    link_args["contractid"] = contract_id
                    if isinstance(link_args.get("args"), dict):
                        link_args["args"]["contractid"] = contract_id
            elif is_coastal and name == "SLOT: DISGUISE":
                item["children"] = [
                    {
                        "view": "menu3.MenuElement",
                        "data": {"name": "Default Suit"},
                        "actions": {
                            "accept": {
                                "loadout_equip_unequip": {
                                    "slotid": "3",
                                    "mode": "unequip",
                                    "instance": {},
                                }
                            }
                        },
                    }
                ] + [
                    {
                        "view": "menu3.MenuElement",
                        "data": {"name": label},
                        "actions": {
                            "accept": {
                                "loadout_equip_unequip": {
                                    "slotid": "3",
                                    "mode": "equip",
                                    "instance": {
                                        "InstanceId": inst_id,
                                        "Unlockable": {
                                            "Id": token_id,
                                            "Properties": {"RepositoryId": token_id},
                                        },
                                    },
                                }
                            }
                        },
                    }
                    for inst_id, label, token_id in _COASTAL_DISGUISES
                ]
            elif is_coastal and name == "ENTRANCE":
                item["children"] = [
                    {
                        "view": "menu3.MenuElement",
                        "data": {"name": label},
                        "actions": {
                            "accept": {
                                "enable-entrance": {"target": ent_id},
                            }
                        },
                    }
                    for label, ent_id in _COASTAL_ENTRANCES
                ] + [
                    {
                        "view": "menu3.MenuElement",
                        "data": {"name": "All / Default"},
                        "actions": {
                            "accept": {
                                "enable-entrance": {"target": ""},
                            }
                        },
                    }
                ]
    return page


def _log_request(
    request: Request,
    body_bytes: bytes,
    status_code: int,
    note: str = "",
) -> None:
    entry = LoggedRequest(
        timestamp=datetime.now(timezone.utc).isoformat(),
        mode=SERVER_MODE,
        method=request.method,
        url=str(request.url),
        path=request.url.path,
        query=dict(request.query_params),
        headers=dict(request.headers),
        body_text=body_bytes.decode("utf-8", errors="replace"),
        body_size=len(body_bytes),
        client=f"{request.client.host}:{request.client.port}" if request.client else "",
        status_code=status_code,
        note=note,
    )
    with REQUESTS_LOG.open("a", encoding="utf-8") as fh:
        fh.write(entry.model_dump_json() + "\n")
    print(f"[{SERVER_MODE}] {request.method} {request.url.path} ({len(body_bytes)}B) -> {status_code} {note}")


@app.get("/_health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "mode": SERVER_MODE, "log_file": str(REQUESTS_LOG)}


@app.get("/ui/dark_bg.png")
async def dark_bg() -> Response:
    return Response(content=_DARK_BG_PNG, media_type="image/png")


@app.get("/ui/panel_bg.png")
async def panel_bg() -> Response:
    return Response(content=_PANEL_BG_PNG, media_type="image/png")


@app.api_route(
    "/{full_path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
)
async def catch_all(full_path: str, request: Request) -> Response:
    body_bytes = await request.body()
    path = "/" + full_path.lstrip("/")

    if SERVER_MODE == "mock":
        if path == "/files/onlineversionconfig.json":
            data = _load_seed_json("onlineversionconfig.json")
            if data is not None:
                _log_request(request, body_bytes, 200, "seed:onlineversionconfig.json")
                return JSONResponse(content=data, status_code=200)

        if path.rstrip("/").endswith("authentication/api/dev/Init"):
            data = _load_seed_json("auth_dev_init.json")
            if data is not None:
                _log_request(request, body_bytes, 200, "seed:auth_dev_init.json")
                return JSONResponse(content=data, status_code=200)

        if path.rstrip("/").endswith("/oauth/token"):
            token_resp = {
                "token_type": "bearer",
                "access_token": "local-dev-access-token",
                "refresh_token": "local-dev-refresh-token",
                "expires_in": 86400,
            }
            _log_request(request, body_bytes, 200, "stub:oauth_token")
            return JSONResponse(content=token_resp, status_code=200)

        if path.rstrip("/").endswith("ProfileService/ResolvePlatformId"):
            profile = _load_seed_json("profile.json")
            if profile is not None:
                _log_request(request, body_bytes, 200, "seed:profile.json")
                return JSONResponse(content=profile, status_code=200)

        if path.rstrip("/").endswith("ProfileService/CreateProfile"):
            profile = _load_seed_json("profile.json")
            if profile is not None:
                _log_request(request, body_bytes, 200, "seed:profile.json")
                return JSONResponse(content=profile, status_code=200)

        if path.rstrip("/").endswith("ProfileService/GetProfile"):
            profile = _load_seed_json("profile.json")
            if profile is not None:
                _log_request(request, body_bytes, 200, "seed:profile.json")
                return JSONResponse(content=profile, status_code=200)

        if path.rstrip("/").endswith("ProfileService/UpdateProfileWithRef"):
            global _PROFILE_STATE
            updated = None
            try:
                payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
                if isinstance(payload, dict) and isinstance(payload.get("updatedProfileData"), dict):
                    updated = payload["updatedProfileData"]
            except json.JSONDecodeError:
                pass
            if updated is not None:
                _PROFILE_STATE = updated
                _log_request(request, body_bytes, 200, "mem:update_profile_with_ref")
                return JSONResponse(content=updated, status_code=200)
            profile = _load_seed_json("profile.json")
            if profile is not None:
                _log_request(request, body_bytes, 200, "seed:profile.json")
                return JSONResponse(content=profile, status_code=200)

        if path.rstrip("/").endswith("ProfileService/UpdateExtensions"):
            _log_request(request, body_bytes, 200, "stub:update_extensions")
            return JSONResponse(content={}, status_code=200)

        if path.rstrip("/").endswith("AuthenticationService/RenewBlobSignature"):
            blob = _load_seed_json("blob_signature.json")
            if blob is not None:
                _log_request(request, body_bytes, 200, "seed:blob_signature.json")
                return JSONResponse(content=blob, status_code=200)

        if path.rstrip("/").endswith("resources/api/file/onlineconfig"):
            data = _load_seed_json("onlineconfig.json")
            if data is not None:
                _log_request(request, body_bytes, 200, "seed:onlineconfig.json")
                return JSONResponse(content=data, status_code=200)

        if path.rstrip("/").endswith("EventsService/SaveAndSynchronizeEvents"):
            _record_events(body_bytes)
            _log_request(request, body_bytes, 200, "stub:events_sync")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("EventsService/SaveEvents"):
            _record_events(body_bytes)
            _log_request(request, body_bytes, 200, "stub:events_save")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("GamePersistentDataService/GetData"):
            _log_request(request, body_bytes, 200, "stub:persistent_get")
            return JSONResponse(content={}, status_code=200)

        if path.rstrip("/").endswith("GamePersistentDataService/SaveData"):
            _log_request(request, body_bytes, 200, "stub:persistent_save")
            return JSONResponse(content={}, status_code=200)

        if path.rstrip("/").endswith("ContractsService/Get"):
            req_cid = ""
            try:
                payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
                if isinstance(payload, dict):
                    req_cid = str(payload.get("id") or payload.get("contractId") or payload.get("contractid") or "")
            except json.JSONDecodeError:
                pass
            contract = _get_contract(req_cid)
            if contract is not None:
                note = f"seed:contracts.json#{req_cid}" if req_cid and contract.get("Metadata", {}).get("Id") == req_cid and req_cid != "00000000-0000-0000-0000-000000000200" else "seed:contract_default.json"
                _log_request(request, body_bytes, 200, note)
                return JSONResponse(content=contract, status_code=200)

        if path.rstrip("/").endswith("ContractsService/GetLeaderboard"):
            req_cid = ""
            low_rank = 0
            high_rank = 9
            try:
                payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
                if isinstance(payload, dict):
                    req_cid = str(payload.get("contractid") or payload.get("contractId") or "")
                    if isinstance(payload.get("lowRank"), (int, float)):
                        low_rank = int(payload["lowRank"])
                    if isinstance(payload.get("highRank"), (int, float)):
                        high_rank = int(payload["highRank"])
            except json.JSONDecodeError:
                pass
            rows = _build_leaderboard_api_rows(req_cid, low_rank, high_rank)
            _log_request(request, body_bytes, 200, "dyn:get_leaderboard")
            return JSONResponse(content=rows, status_code=200)

        if path.rstrip("/").endswith("ChallengesService/GetAssociatedChallenges"):
            _log_request(request, body_bytes, 200, "stub:challenges_associated")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("ChallengesService/GetAssociatedChallengesIds"):
            _log_request(request, body_bytes, 200, "stub:challenges_ids")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("ChallengesService/GetProgression"):
            _log_request(request, body_bytes, 200, "stub:challenges_progression")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("ChallengesService/GetProgressionList"):
            _log_request(request, body_bytes, 200, "stub:challenges_progression_list")
            return JSONResponse(content=[], status_code=200)

        if path.rstrip("/").endswith("MessageCenterService/GetPlayNextCampaignItem") or path.rstrip("/").endswith("MessageCenterService/GetPlayNextSecretWarItem"):
            nxt = _load_seed_json("next_campaign_item.json")
            if nxt is not None:
                _log_request(request, body_bytes, 200, "seed:next_campaign_item.json")
                return JSONResponse(content=nxt, status_code=200)

        if path.startswith("/profiles/page/"):
            page_name = path.removeprefix("/profiles/page/").strip("/")
            sid = request.query_params.get("contractSessionId", "")
            bg_url = f"{str(request.base_url).rstrip('/')}/ui/dark_bg.png"
            if page_name == "hub":
                panel_url = f"{str(request.base_url).rstrip('/')}/ui/panel_bg.png"
                hub = _build_hub_page(panel_url)
                if hub is not None:
                    _log_request(request, body_bytes, 200, "dyn:hub")
                    return JSONResponse(content=hub, status_code=200)
            if page_name == "scoreoverview":
                _log_request(request, body_bytes, 200, "dyn:scoreoverview")
                return JSONResponse(content=_build_score_overview(sid), status_code=200)
            if page_name == "scoredetails":
                cid = request.query_params.get("contractId", "") or request.query_params.get("contractid", "")
                from_page = request.query_params.get("from", "")
                _log_request(request, body_bytes, 200, "dyn:scoredetails")
                return JSONResponse(content=_build_score_details_page(sid, bg_url, cid, from_page), status_code=200)
            if page_name == "loadout":
                cid = request.query_params.get("contractid", "") or request.query_params.get("contractId", "")
                loadout = _build_loadout_page(cid)
                if loadout is not None:
                    _log_request(request, body_bytes, 200, f"dyn:loadout#{cid or 'default'}")
                    return JSONResponse(content=loadout, status_code=200)
            if page_name == "leaderboards":
                cid = request.query_params.get("contractid", "") or request.query_params.get("contractId", "")
                _log_request(request, body_bytes, 200, "dyn:leaderboards")
                return JSONResponse(content=_build_leaderboards_page(cid, bg_url), status_code=200)
            if page_name and "/" not in page_name:
                seed_file = f"page_{page_name}.json"
                data = _load_seed_json(seed_file)
                if data is not None:
                    _log_request(request, body_bytes, 200, f"seed:{seed_file}")
                    return JSONResponse(content=data, status_code=200)

        if path.rstrip("/").endswith("metrics/api/data"):
            _log_request(request, body_bytes, 200, "stub:metrics")
            return JSONResponse(content={}, status_code=200)

    _log_request(request, body_bytes, 200, "catch-all")
    return JSONResponse(content={}, status_code=200)
