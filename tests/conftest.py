"""坞检台 drydock-02 夹具：A级无工单仍闯贯验。

事故复现夹具必须能在任何测试前独立搭出「远航十八 + A级已确认缺陷 + 零工单」
的最小现场，不依赖 seed 的偶然顺序。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# db.py 在 import 时固化 DATA_DIR；先于任何 test module 指向可写临时目录，
# 各用例再由 fresh_db 夹具切到独立 tmp_path。
os.environ.setdefault("DRYDOCK_DATA", tempfile.mkdtemp(prefix="drydock-pytest-"))


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """每个用例一套全新 sqlite，避免模块级 db.DB_PATH 被前面的用例污染."""
    import db

    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "drydock.sqlite3")
    db.init_schema()
    yield db


@pytest.fixture()
def a_grade_missing_wo_bypass(fresh_db):
    """夹具「A级无工单仍闯贯验」: 远航十八有一条 A 级已确认缺陷，且没有任何工单."""
    from services.defect_triage import grade_defect
    from services.ship_registry import create_ship

    ship = create_ship(
        {
            "imo_code": "9456677",
            "ship_name": "远航十八",
            "ship_type": "油化船",
            "gross_tonnage": 42800.0,
            "flag_state": "巴拿马",
            "dock_status": "在港待坞",
        },
        "dispatcher",
    )
    defect = grade_defect(
        {
            "ship_id": ship["id"],
            "defect_code": "DEF-A-018",
            "location": "货舱围壁",
            "grade": "A",
            "description": "A级结构裂纹，须齐套工单闭环",
            "status": "已确认",
        },
        "dispatcher",
    )
    return {
        "ship_id": int(ship["id"]),
        "ship": ship,
        "defect_id": int(defect["id"]),
        "defect": defect,
    }


@pytest.fixture()
def client(fresh_db):
    """真 Starlette 测试客户端，用于巡页接口可按见到卡片列表."""
    from starlette.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        resp = c.post(
            "/login",
            data={"username": "dispatcher", "password": "drydock"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        yield c
