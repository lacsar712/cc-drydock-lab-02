"""drydock-02 · 失败测乙：对账把闯验影误标齐套假绿。

红线：跨表对账（缺陷 → 工单 → 贯验）不得把「无工单硬闯」的影子记成齐套；
齐套灯与结论必须分栏，不得一笔糊成绿灯。
"""
from __future__ import annotations

from services.exit_survey import build_checklist, complete_survey, create_survey, survey_reconciliation
from services.repair_ticket import list_work_orders


def test_reconciliation_does_not_mask_bypass_as_complete(a_grade_missing_wo_bypass):
    ship_id = a_grade_missing_wo_bypass["ship_id"]
    survey = create_survey({"ship_id": ship_id, "survey_no": "EX-02-B-001"}, "dispatcher")
    complete_survey(int(survey["id"]), "dispatcher")

    lines = survey_reconciliation(ship_id)
    assert lines, "对账必须产出逐船/逐缺陷行，不允许空表糊过去"
    for line in lines:
        if line["grade"] == "A" and line["wo_count"] == 0:
            # 无工单的 A 级缺陷，其齐套灯必须是 False，且结论列必须独立存在
            assert line["kit_complete"] is False
            assert line["verdict"] != "通过"


def test_checklist_false_when_a_grade_defect_uncovered(a_grade_missing_wo_bypass):
    """即便存在其它已关闭工单，未覆盖的 A 级缺陷仍须压住 hull_repair."""
    from services.defect_triage import grade_defect

    ship_id = a_grade_missing_wo_bypass["ship_id"]
    # 追加一条与 A 级缺陷无关的、已关闭的 B 级工单
    from services.repair_ticket import close_work_order, open_work_order

    other = grade_defect(
        {
            "ship_id": ship_id,
            "defect_code": "DEF-B-002",
            "location": "甲板",
            "grade": "B",
            "description": "B级局部锈蚀",
            "status": "已确认",
        },
        "dispatcher",
    )
    wo = open_work_order(
        {
            "ship_id": ship_id,
            "wo_no": "WO-02-B-002",
            "trade": "船体",
            "scope_text": "补漆",
            "defect_id": int(other["id"]),
        },
        "dispatcher",
    )
    close_work_order(int(wo["id"]), "dispatcher")
    assert list_work_orders(ship_id)  # 至少一张已关闭工单

    checklist = build_checklist(ship_id)
    assert checklist["hull_repair"] is False, "未覆盖 A 级缺陷不得被无关工单洗成齐套"
