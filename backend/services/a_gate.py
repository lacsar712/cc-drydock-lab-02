"""A级工单贯验闸 — 正式贯验链与旁影链拆开（骨签 drydock-02）.

正式链：`a_gate_seals` 吞「齐套工单闸印」，一个贯验单只封一次，SQLite 触发器拒回刷。
旁影链：`a_gate_shadows` 只记「缺工单硬闯影」，非权威、单列，永不进入正式读集与总览。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from db import connect, execute, fetch_all, fetch_one

SEAL_KIND_OFFICIAL = "official"
SHADOW_KIND_MISSING_WO = "缺工单硬闯影"


def _defect_wos(conn, defect_id: int, ship_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT * FROM repair_work_orders
        WHERE defect_id = ? AND ship_id = ?
        ORDER BY id DESC
        """,
        (defect_id, ship_id),
    )


def _defect_kit(conn, defect_id: int, ship_id: int) -> tuple[int, bool]:
    """返回 (工单数, 是否齐套)；齐套 = 至少一张工单且全部已关闭."""
    wos = _defect_wos(conn, defect_id, ship_id)
    kit = bool(wos) and all(w["status"] == "已关闭" for w in wos)
    return len(wos), kit


def confirmed_a_defects(conn, ship_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT * FROM defect_grades
        WHERE ship_id = ? AND grade = 'A' AND status = '已确认'
        ORDER BY id
        """,
        (ship_id,),
    )


def uncovered_a_defects(conn, ship_id: int) -> list[dict[str, Any]]:
    """A级已确认缺陷中缺齐套工单者."""
    out: list[dict[str, Any]] = []
    for defect in confirmed_a_defects(conn, ship_id):
        _count, kit = _defect_kit(conn, int(defect["id"]), ship_id)
        if not kit:
            out.append(defect)
    return out


def checklist_in_conn(conn, ship_id: int) -> dict[str, bool]:
    """同事务内计算齐套灯与正式贯验结论所需的全部布尔项."""
    a_defects = confirmed_a_defects(conn, ship_id)
    a_gate_kit = all(_defect_kit(conn, int(d["id"]), ship_id)[1] for d in a_defects)

    readings = fetch_all(conn, "SELECT verdict FROM thickness_readings WHERE ship_id = ?", (ship_id,))
    thickness_ok = all(r["verdict"] != "不合格" for r in readings)

    open_wo = fetch_one(
        conn,
        "SELECT COUNT(*) AS n FROM repair_work_orders WHERE ship_id = ? AND status != '已关闭'",
        (ship_id,),
    )
    hull_ok = int(open_wo["n"]) == 0 if open_wo else True

    cert = fetch_one(
        conn,
        "SELECT COUNT(*) AS n FROM seaworth_certificates WHERE ship_id = ? AND status = '正式'",
        (ship_id,),
    )
    cert_ready = int(cert["n"]) > 0 if cert else False

    return {
        "a_gate_kit": a_gate_kit,
        "hull_repair": hull_ok and a_gate_kit,
        "thickness_ok": thickness_ok,
        "cert_ready": cert_ready,
    }


def evaluate_checks(ship_id: int) -> dict[str, bool]:
    with connect() as conn:
        return checklist_in_conn(conn, ship_id)


def build_fingerprint(ship_id: int, survey_id: int, checklist: dict[str, bool], verdict: str) -> str:
    payload = json.dumps(
        {
            "ship_id": ship_id,
            "survey_id": survey_id,
            "checklist": checklist,
            "verdict": verdict,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def seal_survey(
    conn,
    ship_id: int,
    survey_id: int,
    checklist: dict[str, bool],
    verdict: str,
    actor: str,
    now: str,
) -> dict[str, Any]:
    """封存正式闸印；同一贯验单只封一次，重入返回既有闸印."""
    existing = fetch_one(conn, "SELECT * FROM a_gate_seals WHERE survey_id = ?", (survey_id,))
    if existing:
        return existing
    fingerprint = build_fingerprint(ship_id, survey_id, checklist, verdict)
    execute(
        conn,
        """
        INSERT INTO a_gate_seals
        (ship_id, survey_id, kit_complete, verdict, checklist_json, fingerprint,
         seal_kind, sealed_by, sealed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ship_id,
            survey_id,
            1 if checklist["a_gate_kit"] else 0,
            verdict,
            json.dumps(checklist, ensure_ascii=False, sort_keys=True),
            fingerprint,
            SEAL_KIND_OFFICIAL,
            actor,
            now,
        ),
    )
    return fetch_one(conn, "SELECT * FROM a_gate_seals WHERE survey_id = ?", (survey_id,)) or {}


def record_shadow(
    conn,
    ship_id: int,
    survey_id: int | None,
    defect: dict[str, Any],
    actor: str,
    now: str,
) -> dict[str, Any]:
    """同事务旁影双写：缺工单硬闯影，非权威单列."""
    detail = f"{defect['defect_code']}@{defect['location']} 缺齐套工单"
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "ship_id": ship_id,
                "survey_id": survey_id,
                "defect_id": defect["id"],
                "kind": SHADOW_KIND_MISSING_WO,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    sid = execute(
        conn,
        """
        INSERT INTO a_gate_shadows
        (ship_id, survey_id, shadow_kind, grade, defect_id, fingerprint, detail,
         is_authoritative, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            ship_id,
            survey_id,
            SHADOW_KIND_MISSING_WO,
            defect.get("grade"),
            int(defect["id"]),
            fingerprint,
            detail,
            now,
        ),
    )
    return fetch_one(conn, "SELECT * FROM a_gate_shadows WHERE id = ?", (sid,)) or {}


def seal_for_survey(survey_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return fetch_one(conn, "SELECT * FROM a_gate_seals WHERE survey_id = ?", (survey_id,))


def list_gate_seals(ship_id: int | None = None) -> list[dict[str, Any]]:
    """正式贯验集合（唯一权威读集）."""
    with connect() as conn:
        sql = """
            SELECT g.*, s.ship_name, e.survey_no
            FROM a_gate_seals g
            JOIN ships s ON s.id = g.ship_id
            LEFT JOIN exit_surveys e ON e.id = g.survey_id
            WHERE g.seal_kind = 'official'
        """
        if ship_id:
            return fetch_all(conn, sql + " AND g.ship_id = ? ORDER BY g.id DESC", (ship_id,))
        return fetch_all(conn, sql + " ORDER BY g.id DESC")


def list_gate_shadows(ship_id: int | None = None) -> list[dict[str, Any]]:
    """旁影单列，仅审计，不参与正式读集."""
    with connect() as conn:
        sql = """
            SELECT h.*, s.ship_name, e.survey_no
            FROM a_gate_shadows h
            JOIN ships s ON s.id = h.ship_id
            LEFT JOIN exit_surveys e ON e.id = h.survey_id
        """
        if ship_id:
            return fetch_all(conn, sql + " WHERE h.ship_id = ? ORDER BY h.id DESC", (ship_id,))
        return fetch_all(conn, sql + " ORDER BY h.id DESC")


def latest_seal_for_ship(conn, ship_id: int) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT * FROM a_gate_seals
        WHERE ship_id = ? AND seal_kind = 'official'
        ORDER BY id DESC LIMIT 1
        """,
        (ship_id,),
    )
