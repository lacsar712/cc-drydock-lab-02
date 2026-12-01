"""drydock-02 · 争用失败测：关单与贯验同窗无锁双成，互盖齐套灯。

红线：
1. 齐套灯（kit_complete）与结论（verdict）在闸印中必须成对一致；
2. 先手结论一经封存，后到关单不得回刷改灯；
3. 双席并发抢写须串行化，不得出现数据库锁错误或双绿糊灯。
"""
from __future__ import annotations

import threading

from services.a_gate import evaluate_checks, list_gate_seals, seal_for_survey
from services.exit_survey import complete_survey, create_survey
from services.repair_ticket import close_work_order, open_work_order
from services.seaworth_cert import create_draft, issue_formal_from_draft


def _prep_open_wo_survey(tag: str, with_cert: bool = False):
    from services.defect_triage import grade_defect
    from services.ship_registry import create_ship

    ship = create_ship(
        {
            "imo_code": f"9900{tag}",
            "ship_name": f"抢锁船{tag}",
            "ship_type": "油化船",
            "gross_tonnage": 30000.0,
            "flag_state": "巴拿马",
            "dock_status": "坞内检修",
        },
        "dispatcher",
    )
    defect = grade_defect(
        {
            "ship_id": ship["id"],
            "defect_code": f"DEF-A-{tag}",
            "location": "货舱纵桁",
            "grade": "A",
            "description": "A级裂纹待闭环",
            "status": "已确认",
        },
        "dispatcher",
    )
    wo = open_work_order(
        {
            "ship_id": ship["id"],
            "wo_no": f"WO-RACE-{tag}",
            "trade": "船体",
            "scope_text": "裂纹补强",
            "defect_id": int(defect["id"]),
        },
        "dispatcher",
    )
    if with_cert:
        draft = create_draft(
            {"ship_id": ship["id"], "cert_no": f"SWC-{tag}-DR", "remarks": "race fixture"},
            "dispatcher",
        )
        issue_formal_from_draft(int(draft["id"]), f"SWC-{tag}-FM", "dispatcher")
    survey = create_survey({"ship_id": ship["id"], "survey_no": f"EX-RACE-{tag}"}, "dispatcher")
    return int(ship["id"]), int(wo["id"]), int(survey["id"])


def test_complete_before_close_keeps_first_conclusion(fresh_db):
    """先手贯验（工单未关）判不通过，后到关单不得把闸印改绿."""
    ship_id, wo_id, survey_id = _prep_open_wo_survey("A")
    row = complete_survey(survey_id, "dispatcher")
    assert row["result"] == "不通过"
    assert row["gate_clearance"] == "未放行"

    seal = seal_for_survey(survey_id)
    assert seal is not None, "贯验结论必须落闸印，不能只写 exit_surveys 一行"
    assert int(seal["kit_complete"]) == 0
    assert seal["verdict"] == "不通过"
    first_fingerprint = seal["fingerprint"]

    close_work_order(wo_id, "dispatcher")
    seal_after = seal_for_survey(survey_id)
    assert seal_after["fingerprint"] == first_fingerprint, "后到关单回刷了先手闸印"
    assert int(seal_after["kit_complete"]) == 0
    assert seal_after["verdict"] == "不通过"


def test_close_before_complete_lets_gate_through(fresh_db):
    """先关单后贯验：同一事务锁下读到齐套，结论才可为通过."""
    ship_id, wo_id, survey_id = _prep_open_wo_survey("B", with_cert=True)
    close_work_order(wo_id, "dispatcher")
    checks = evaluate_checks(ship_id)
    assert checks["a_gate_kit"] is True
    assert checks["cert_ready"] is True
    row = complete_survey(survey_id, "dispatcher")
    assert row["result"] == "通过"
    assert row["gate_clearance"] == "已放行"
    seal = seal_for_survey(survey_id)
    assert int(seal["kit_complete"]) == 1
    assert seal["verdict"] == "通过"


def test_concurrent_close_and_complete_serialize(fresh_db):
    """双席抢锁：并发 10 轮，闸印须成对一致且封存后不改."""
    results = []
    for i in range(10):
        ship_id, wo_id, survey_id = _prep_open_wo_survey(f"C{i:02d}", with_cert=True)
        barrier = threading.Barrier(2)
        errors: list[BaseException] = []
        outcome: dict[str, object] = {}

        def do_close() -> None:
            try:
                barrier.wait(timeout=5)
                outcome["close"] = close_work_order(wo_id, "dispatcher")
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def do_complete() -> None:
            try:
                barrier.wait(timeout=5)
                outcome["complete"] = complete_survey(survey_id, "dispatcher")
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=do_close), threading.Thread(target=do_complete)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        assert not errors, f"并发抢写抛出异常: {errors!r}"
        row = outcome["complete"]
        assert row["result"] in {"通过", "不通过"}
        expected_gate = "已放行" if row["result"] == "通过" else "未放行"
        assert row["gate_clearance"] == expected_gate, "结论与门禁被双写糊成互盖"

        seal = seal_for_survey(survey_id)
        assert (int(seal["kit_complete"]) == 1) == (seal["verdict"] == "通过")
        assert seal["verdict"] == row["result"]
        # 封存后再次关单（已关）不得回刷闸印
        close_work_order(wo_id, "dispatcher")
        assert seal_for_survey(survey_id)["fingerprint"] == seal["fingerprint"]
        results.append(row["result"])

    assert len(results) == 10
    seals = list_gate_seals()
    assert all(s["seal_kind"] == "official" for s in seals)
