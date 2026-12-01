"""drydock-02 · 三处独立防线分别见红后转绿，禁止单点救三红。

假绿三分落点：
  repair_ticket  —— 齐套灯单列、跨船挂单拒绝；
  exit_survey    —— 正式闸印封存 + 拒回刷（不做旁路兜底）；
  defect_triage  —— A级无工单在缺陷台账即显「未齐套」；
  dock_intake    —— 同键复核（仅一处，不得代替上面三处）。
"""
from __future__ import annotations

import pytest


# ---------------------------------------------------------------- repair_ticket
def test_repair_ticket_kit_light_separate(a_grade_missing_wo_bypass):
    from services.repair_ticket import a_grade_kit_board, work_order_kit, list_work_orders
    import db

    ship_id = a_grade_missing_wo_bypass["ship_id"]
    assert list_work_orders(ship_id) == []
    board = a_grade_kit_board(ship_id)
    assert board and board[0]["kit_complete"] is False
    assert board[0]["kit_light"] == "未齐套"
    with db.connect() as conn:
        kit = work_order_kit(conn, ship_id, a_grade_missing_wo_bypass["defect_id"])
    assert kit["wo_count"] == 0 and kit["kit_complete"] is False


def test_repair_ticket_rejects_cross_ship_work_order(fresh_db):
    from services.defect_triage import grade_defect
    from services.repair_ticket import open_work_order
    from services.ship_registry import create_ship

    a = create_ship({"imo_code": "9711001", "ship_name": "甲船", "ship_type": "散货船",
                     "gross_tonnage": 20000.0, "flag_state": "中国"}, "dispatcher")
    b = create_ship({"imo_code": "9711002", "ship_name": "乙船", "ship_type": "散货船",
                     "gross_tonnage": 20000.0, "flag_state": "中国"}, "dispatcher")
    defect = grade_defect(
        {"ship_id": a["id"], "defect_code": "DEF-A-X", "location": "外板", "grade": "A",
         "description": "裂纹", "status": "已确认"},
        "dispatcher",
    )
    with pytest.raises(ValueError):
        open_work_order(
            {"ship_id": b["id"], "wo_no": "WO-CROSS-1", "trade": "船体",
             "scope_text": "补强", "defect_id": int(defect["id"])},
            "dispatcher",
        )


# ---------------------------------------------------------------- exit_survey
def test_exit_survey_seal_cannot_be_overwritten(a_grade_missing_wo_bypass):
    import sqlite3

    from services.a_gate import seal_for_survey
    from services.exit_survey import complete_survey, create_survey
    import db

    ship_id = a_grade_missing_wo_bypass["ship_id"]
    survey = create_survey({"ship_id": ship_id, "survey_no": "EX-SEAL-01"}, "dispatcher")
    row = complete_survey(int(survey["id"]), "dispatcher")
    assert row["result"] == "不通过"

    seal = seal_for_survey(int(survey["id"]))
    before = seal["fingerprint"]

    with db.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE a_gate_seals SET verdict = '通过', kit_complete = 1 WHERE id = ?", (seal["id"],))

    # 再次 complete 也不得把结论翻绿
    row2 = complete_survey(int(survey["id"]), "dispatcher")
    assert row2["result"] == "不通过"
    assert seal_for_survey(int(survey["id"]))["fingerprint"] == before


def test_exit_survey_shadow_not_in_official_readset(a_grade_missing_wo_bypass):
    from services.a_gate import list_gate_seals, list_gate_shadows
    from services.exit_survey import complete_survey, create_survey

    ship_id = a_grade_missing_wo_bypass["ship_id"]
    survey = create_survey({"ship_id": ship_id, "survey_no": "EX-SHADOW-01"}, "dispatcher")
    complete_survey(int(survey["id"]), "dispatcher")

    seals = list_gate_seals()
    official = [s for s in seals if int(s["survey_id"]) == int(survey["id"])]
    assert len(official) == 1
    assert official[0]["verdict"] == "不通过"
    shadows = list_gate_shadows()
    assert shadows, "旁影须单列记录缺工单硬闯影"
    assert all(int(s["is_authoritative"]) == 0 for s in shadows)
    # 旁影不得出现在正式读集的指纹里
    official_fps = {s["fingerprint"] for s in official}
    shadow_fps = {s["fingerprint"] for s in shadows}
    assert official_fps.isdisjoint(shadow_fps)


# ---------------------------------------------------------------- defect_triage
def test_defect_triage_kit_light_column(a_grade_missing_wo_bypass):
    from services.defect_triage import list_defects

    rows = list_defects(a_grade_missing_wo_bypass["ship_id"])
    a_rows = [r for r in rows if r["grade"] == "A"]
    assert a_rows, "A级缺陷必须可见"
    assert all(r["kit_light"] == "未齐套" for r in a_rows)
    assert all(int(r["wo_count"]) == 0 for r in a_rows)


# ---------------------------------------------------------------- dock_intake (single point)
def test_dock_intake_single_point_not_saving_reds(fresh_db):
    """进坞申请侧只做同键复核，不得代替齐套闸；即便申请/进坞推进照常，贯验仍须被闸住."""
    from services.dock_intake import advance_application, create_application
    from services.exit_survey import build_checklist
    from services.ship_registry import create_ship

    ship = create_ship({"imo_code": "9712001", "ship_name": "进坞测试船", "ship_type": "散货船",
                        "gross_tonnage": 18000.0, "flag_state": "中国"}, "dispatcher")
    app = create_application(
        {"ship_id": ship["id"], "apply_no": "DA-T-01", "planned_berth": "1号坞位",
         "planned_start": "2026-12-02", "planned_end": "2026-12-05"},
        "dispatcher",
    )
    advanced = advance_application(int(app["id"]), "进坞中", "dispatcher")
    assert advanced["status"] == "进坞中"

    # 进坞流程顺利，不代表贯验可放行：无 A 级齐套闸则 hull_repair 应否
    checklist = build_checklist(int(ship["id"]))
    # 此船无 A 级缺陷，故齐套灯为真；若插一条 A 级无工单缺陷，必须翻红
    from services.defect_triage import grade_defect

    grade_defect({"ship_id": ship["id"], "defect_code": "DEF-A-77", "location": "舷侧",
                  "grade": "A", "description": "裂纹", "status": "已确认"}, "dispatcher")
    checklist_after = build_checklist(int(ship["id"]))
    assert checklist_after["a_gate_kit"] is False
    assert checklist_after["hull_repair"] is False


# ---------------------------------------------------------------- 巡页：工单/贯验卡片列表
def test_pages_show_workorder_and_survey_cards(client):
    # client 夹具会触发 seed；远航十八在种子里带一条 A 级已确认无工单缺陷
    ships = client.get("/api/ships").json()["items"]
    ship = next(s for s in ships if s["ship_name"] == "远航十八")
    ship_id = int(ship["id"])

    wo_payload = client.get("/api/work-orders?ship_id=%d" % ship_id).json()
    assert wo_payload["a_gate_kit"], "工单页须出 A 级齐套看板卡片"
    assert wo_payload["a_gate_kit"][0]["kit_light"] == "未齐套"

    survey = client.post("/api/surveys", json={"ship_id": ship_id, "survey_no": "EX-PAGE-01"}).json()
    client.post("/api/surveys/%d/complete" % int(survey["item"]["id"]), json={})
    survey_payload = client.get("/api/surveys?ship_id=%d" % ship_id).json()
    assert survey_payload["gate_seals"], "贯验页须出正式闸印卡片"
    assert survey_payload["shadows"], "贯验页须出旁影单列卡片"
    assert survey_payload["reconciliation"], "贯验页须出跨表对账卡片"
    seal = survey_payload["gate_seals"][0]
    assert int(seal["kit_complete"]) == 0 and seal["verdict"] == "不通过"
