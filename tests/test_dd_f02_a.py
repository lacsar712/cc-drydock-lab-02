"""drydock-02 · 失败测甲：A级无工单仍闯贯验时正式行仍增。

红线：A级已确认缺陷若没有任何齐套工单，出坞贯验不得判「通过 / 已放行」；
且不得新增一条正式放行的 exit_surveys 行。
"""
from __future__ import annotations

from services.exit_survey import build_checklist, complete_survey, create_survey, list_surveys
from services.repair_ticket import list_work_orders


def test_a_grade_without_wo_blocks_checklist(a_grade_missing_wo_bypass):
    ship_id = a_grade_missing_wo_bypass["ship_id"]
    # 现场确无任何工单
    assert list_work_orders(ship_id) == []

    checklist = build_checklist(ship_id)
    # 旧逻辑 hull_repair 会因「零未关闭工单」误判为 True（即假绿），本支必须红
    assert checklist["hull_repair"] is False


def test_a_grade_without_wo_cannot_create_passed_survey(a_grade_missing_wo_bypass):
    ship_id = a_grade_missing_wo_bypass["ship_id"]
    survey = create_survey({"ship_id": ship_id, "survey_no": "EX-02-A-001"}, "dispatcher")
    before_pass = [s for s in list_surveys(ship_id) if s["result"] == "通过"]
    assert before_pass == []

    row = complete_survey(int(survey["id"]), "dispatcher")
    assert row["result"] == "不通过"
    assert row["gate_clearance"] == "未放行"
    after_pass = [s for s in list_surveys(ship_id) if s["result"] == "通过"]
    assert after_pass == []
