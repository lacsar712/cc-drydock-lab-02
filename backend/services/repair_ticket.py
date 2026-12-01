"""修复工单 service — A级齐套工单侧（骨签 drydock-02）."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from db import connect, execute, fetch_all, fetch_one
from services.defect_triage import list_defects


def work_order_kit(conn, ship_id: int, defect_id: int) -> dict[str, Any]:
    """单缺陷齐套判定：至少一张工单且全部已关闭。"""
    wos = fetch_all(
        conn,
        "SELECT * FROM repair_work_orders WHERE defect_id = ? AND ship_id = ? ORDER BY id DESC",
        (defect_id, ship_id),
    )
    return {
        "wo_count": len(wos),
        "all_closed": bool(wos) and all(w["status"] == "已关闭" for w in wos),
        "kit_complete": bool(wos) and all(w["status"] == "已关闭" for w in wos),
        "wo_nos": [w["wo_no"] for w in wos],
    }


def a_grade_kit_board(ship_id: int | None = None) -> list[dict[str, Any]]:
    """A级已确认缺陷齐套看板（工单页卡片列表用，正式读集）."""
    with connect() as conn:
        if ship_id:
            defects = fetch_all(
                conn,
                """
                SELECT d.*, s.ship_name FROM defect_grades d
                JOIN ships s ON s.id = d.ship_id
                WHERE d.grade = 'A' AND d.status = '已确认' AND d.ship_id = ?
                ORDER BY d.id
                """,
                (ship_id,),
            )
        else:
            defects = fetch_all(
                conn,
                """
                SELECT d.*, s.ship_name FROM defect_grades d
                JOIN ships s ON s.id = d.ship_id
                WHERE d.grade = 'A' AND d.status = '已确认'
                ORDER BY d.id
                """,
            )
        rows: list[dict[str, Any]] = []
        for d in defects:
            kit = work_order_kit(conn, int(d["ship_id"]), int(d["id"]))
            rows.append(
                {
                    "ship_id": d["ship_id"],
                    "ship_name": d["ship_name"],
                    "defect_id": d["id"],
                    "defect_code": d["defect_code"],
                    "location": d["location"],
                    "grade": d["grade"],
                    "wo_count": kit["wo_count"],
                    "wo_nos": "、".join(kit["wo_nos"]) if kit["wo_nos"] else "",
                    "kit_complete": kit["kit_complete"],
                    "kit_light": "齐套" if kit["kit_complete"] else "未齐套",
                }
            )
        return rows


def list_work_orders(ship_id: int | None = None) -> list[dict[str, Any]]:
    with connect() as conn:
        sql = """
        SELECT w.*, s.ship_name, d.defect_code, d.grade
        FROM repair_work_orders w
        JOIN ships s ON s.id = w.ship_id
        LEFT JOIN defect_grades d ON d.id = w.defect_id
        """
        if ship_id:
            return fetch_all(conn, sql + " WHERE w.ship_id = ? ORDER BY w.id DESC", (ship_id,))
        return fetch_all(conn, sql + " ORDER BY w.id DESC")


def open_work_order(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        defect_id = payload.get("defect_id")
        if defect_id is not None:
            defect_id = int(defect_id)
            # 边表与主表同键复核：工单只能挂同船缺陷
            defect = fetch_one(conn, "SELECT ship_id, grade, status FROM defect_grades WHERE id = ?", (defect_id,))
            if not defect:
                raise ValueError("关联缺陷不存在")
            if int(defect["ship_id"]) != int(payload["ship_id"]):
                raise ValueError("工单与缺陷船号不一致，拒绝跨船挂单")
        wid = execute(
            conn,
            """
            INSERT INTO repair_work_orders
            (ship_id, wo_no, defect_id, trade, scope_text, status, dispatcher, started_at, closed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(payload["ship_id"]),
                payload["wo_no"],
                defect_id,
                payload["trade"],
                payload["scope_text"],
                payload.get("status", "待派发"),
                actor,
                payload.get("started_at"),
                None,
            ),
        )
        execute(
            conn,
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (actor, "open", "repair_work_orders", wid, payload["wo_no"], now),
        )
    rows = list_work_orders()
    return next((r for r in rows if r["id"] == wid), {})


def close_work_order(wo_id: int, actor: str) -> dict[str, Any] | None:
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        row = fetch_one(conn, "SELECT * FROM repair_work_orders WHERE id = ?", (wo_id,))
        if not row:
            raise ValueError("工单不存在")
        # 关单只写本表，绝不触碰 a_gate_seals 先手闸印
        execute(
            conn,
            """
            UPDATE repair_work_orders
            SET status = '已关闭', closed_at = COALESCE(closed_at, ?)
            WHERE id = ?
            """,
            (now, wo_id),
        )
        execute(
            conn,
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (actor, "close", "repair_work_orders", wo_id, "已关闭", now),
        )
        return fetch_one(conn, "SELECT * FROM repair_work_orders WHERE id = ?", (wo_id,))


def pending_defects_for_wo() -> list[dict[str, Any]]:
    confirmed = [d for d in list_defects() if d.get("status") == "已确认"]
    return confirmed