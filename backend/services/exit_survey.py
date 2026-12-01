"""出坞贯验 service — 正式贯验链（A级工单贯验闸，骨签 drydock-02）."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from db import connect, execute, fetch_all, fetch_one
from services.a_gate import (
    checklist_in_conn,
    record_shadow,
    seal_survey,
    uncovered_a_defects,
)


def list_surveys(ship_id: int | None = None) -> list[dict[str, Any]]:
    with connect() as conn:
        sql = """
        SELECT e.*, s.ship_name, s.imo_code
        FROM exit_surveys e
        JOIN ships s ON s.id = e.ship_id
        """
        if ship_id:
            return fetch_all(conn, sql + " WHERE e.ship_id = ? ORDER BY e.id DESC", (ship_id,))
        return fetch_all(conn, sql + " ORDER BY e.id DESC")


def build_checklist(ship_id: int, conn=None) -> dict[str, bool]:
    """齐套灯与贯验结论分栏：a_gate_kit 单列，不糊进 hull_repair.

    若传入事务连接，则在该连接内读集，保证与封闸印同窗一致。
    """
    if conn is not None:
        return checklist_in_conn(conn, ship_id)
    with connect() as own:
        return checklist_in_conn(own, ship_id)


def create_survey(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    ship_id = int(payload["ship_id"])
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        checklist = checklist_in_conn(conn, ship_id)
        sid = execute(
            conn,
            """
            INSERT INTO exit_surveys
            (ship_id, survey_no, checklist_json, result, surveyed_by, surveyed_at, gate_clearance)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ship_id,
                payload["survey_no"],
                json.dumps(checklist, ensure_ascii=False, sort_keys=True),
                "待贯验",
                None,
                None,
                "未放行",
            ),
        )
        execute(
            conn,
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (actor, "create", "exit_surveys", sid, payload["survey_no"], now),
        )
    with connect() as conn:
        return fetch_one(conn, "SELECT * FROM exit_surveys WHERE id = ?", (sid,)) or {}


def complete_survey(survey_id: int, actor: str) -> dict[str, Any]:
    """同一事务内：重算齐套 → 封正式闸印 → 缺工单 A 级缺陷写旁影单列.

    结论不再信建单时的 checklist 快照：先手结论以本事务重算的读集为准，
    封存后由触发器拒绝任何后到回刷。
    """
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        row = fetch_one(conn, "SELECT * FROM exit_surveys WHERE id = ?", (survey_id,))
        if not row:
            raise ValueError("贯验单不存在")
        ship_id = int(row["ship_id"])

        # 已封存则结论固定，不再重算（拒绝后到覆盖先手）
        existing_seal = fetch_one(conn, "SELECT * FROM a_gate_seals WHERE survey_id = ?", (survey_id,))
        if existing_seal:
            verdict = existing_seal["verdict"]
            checklist = json.loads(existing_seal["checklist_json"])
        else:
            checklist = checklist_in_conn(conn, ship_id)
            all_ok = all(checklist.values())
            verdict = "通过" if all_ok else "不通过"
            seal_survey(conn, ship_id, survey_id, checklist, verdict, actor, now)
            for defect in uncovered_a_defects(conn, ship_id):
                record_shadow(conn, ship_id, survey_id, defect, actor, now)

        gate = "已放行" if verdict == "通过" else "未放行"
        execute(
            conn,
            """
            UPDATE exit_surveys
            SET result = ?, surveyed_by = ?, surveyed_at = ?, gate_clearance = ?, checklist_json = ?
            WHERE id = ?
            """,
            (verdict, actor, now, gate, json.dumps(checklist, ensure_ascii=False, sort_keys=True), survey_id),
        )
        if verdict == "通过":
            execute(conn, "UPDATE ships SET dock_status = '已出坞' WHERE id = ?", (ship_id,))
        execute(
            conn,
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (actor, "complete", "exit_surveys", survey_id, verdict, now),
        )
    with connect() as conn:
        updated = fetch_one(conn, "SELECT * FROM exit_surveys WHERE id = ?", (survey_id,))
        return updated or {}


def survey_reconciliation(ship_id: int | None = None) -> list[dict[str, Any]]:
    """跨表对账（缺陷 → 工单 → 贯验）逐行分栏，齐套灯与结论勿糊一笔.

    每行一个已确认缺陷：grade / wo_count / all_closed / kit_complete / verdict。
    - kit_complete 只反映该缺陷是否齐套工单；
    - verdict 取该船最新正式闸印结论，否则「待贯验」；
    - 无工单的 A 级缺陷 kit_complete 必为 False，verdict 不得为「通过」。
    """
    with connect() as conn:
        if ship_id:
            defects = fetch_all(
                conn,
                """
                SELECT d.*, s.ship_name
                FROM defect_grades d
                JOIN ships s ON s.id = d.ship_id
                WHERE d.status = '已确认' AND d.ship_id = ?
                ORDER BY d.ship_id, d.id
                """,
                (ship_id,),
            )
        else:
            defects = fetch_all(
                conn,
                """
                SELECT d.*, s.ship_name
                FROM defect_grades d
                JOIN ships s ON s.id = d.ship_id
                WHERE d.status = '已确认'
                ORDER BY d.ship_id, d.id
                """,
            )
        latest_by_ship: dict[int, dict[str, Any]] = {}
        for seal in fetch_all(
            conn, "SELECT * FROM a_gate_seals WHERE seal_kind = 'official' ORDER BY id"
        ):
            latest_by_ship[int(seal["ship_id"])] = seal

        lines: list[dict[str, Any]] = []
        for d in defects:
            ship = int(d["ship_id"])
            wos = fetch_all(
                conn,
                "SELECT status FROM repair_work_orders WHERE defect_id = ? AND ship_id = ?",
                (int(d["id"]), ship),
            )
            wo_count = len(wos)
            all_closed = bool(wos) and all(w["status"] == "已关闭" for w in wos)
            kit_complete = wo_count > 0 and all_closed
            seal = latest_by_ship.get(ship)
            verdict = seal["verdict"] if seal else "待贯验"
            lines.append(
                {
                    "ship_name": d["ship_name"],
                    "defect_code": d["defect_code"],
                    "grade": d["grade"],
                    "wo_count": wo_count,
                    "all_closed": all_closed,
                    "kit_complete": kit_complete,
                    "verdict": verdict,
                    "seal_kind": "official" if seal else None,
                }
            )
        return lines
