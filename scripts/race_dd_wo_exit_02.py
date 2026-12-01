"""race_dd_wo_exit_02 · 关单与贯验同窗双席抢锁（骨签 drydock-02）.

真起 uvicorn（独立临时库），两个线程同时打：
  A 席 POST /api/work-orders/{id}/close
  B 席 POST /api/surveys/{id}/complete
随后核对正式闸印：齐套灯与结论成对一致、封存后不被后到回刷、无库锁异常。

用法:
  python scripts/race_dd_wo_exit_02.py [--rounds 5] [--port 12991]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(CookieJar()),
        urllib.request.HTTPRedirectHandler(),
    )


def _post(opener, base: str, path: str, body: dict, timeout: float = 15.0) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            return int(resp.status), payload
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        return int(exc.code), json.loads(exc.read().decode("utf-8") or "{}")


def _get(opener, base: str, path: str, timeout: float = 15.0) -> dict:
    with opener.open(base + path, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def _login(opener, base: str, user: str, password: str) -> None:
    data = urllib.parse.urlencode({"username": user, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        base + "/login",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    opener.open(req, timeout=15.0)


def _wait_ready(base: str, opener, deadline: float = 40.0) -> None:
    end = time.time() + deadline
    while time.time() < end:
        try:
            with opener.open(base + "/login", timeout=2.0):
                return
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    raise RuntimeError("uvicorn 未在期限内就绪")


def _seed_fixture(opener, base: str, tag: str) -> tuple[int, int]:
    status, ship = _post(
        opener,
        base,
        "/api/ships",
        {
            "imo_code": f"9901{tag}",
            "ship_name": f"抢锁船{tag}",
            "ship_type": "油化船",
            "gross_tonnage": 30000.0,
            "flag_state": "巴拿马",
            "dock_status": "坞内检修",
        },
    )
    assert status == 201, ship
    ship_id = int(ship["item"]["id"])
    status, defect = _post(
        opener,
        base,
        "/api/defects",
        {
            "ship_id": ship_id,
            "defect_code": f"DEF-A-{tag}",
            "location": "货舱纵桁",
            "grade": "A",
            "description": "A级裂纹待闭环",
            "status": "已确认",
        },
    )
    assert status == 201, defect
    defect_id = int(defect["item"]["id"])
    status, wo = _post(
        opener,
        base,
        "/api/work-orders",
        {
            "ship_id": ship_id,
            "wo_no": f"WO-RACE-{tag}",
            "trade": "船体",
            "scope_text": "裂纹补强",
            "defect_id": defect_id,
        },
    )
    assert status == 201, wo
    # 补齐正式适航证：否则即使工单全关，结论也会因缺证判不通过，
    # 无法把「齐套灯 ↔ 最终结论」双绿路径跑出来。
    status, draft = _post(
        opener,
        base,
        "/api/certificates/draft",
        {"ship_id": ship_id, "cert_no": f"SWC-{tag}-DR", "remarks": "race fixture"},
    )
    assert status == 201, draft
    status, formal = _post(
        opener,
        base,
        f"/api/certificates/draft/{int(draft['item']['id'])}/issue",
        {"cert_no": f"SWC-{tag}-FM"},
    )
    assert status == 200, formal
    status, survey = _post(
        opener,
        base,
        "/api/surveys",
        {"ship_id": ship_id, "survey_no": f"EX-RACE-{tag}"},
    )
    assert status == 201, survey
    return int(wo["item"]["id"]), int(survey["item"]["id"])


def run_round(opener_factory, base: str, tag: str) -> dict:
    owner = opener_factory()
    _login(owner, base, "dispatcher", "drydock")
    wo_id, survey_id = _seed_fixture(owner, base, tag)

    errors: list[str] = []
    responses: dict[str, tuple[int, dict]] = {}
    barrier = threading.Barrier(2)

    def seat_close() -> None:
        op = opener_factory()
        _login(op, base, "dispatcher", "drydock")
        try:
            barrier.wait(timeout=5)
            responses["close"] = _post(op, base, f"/api/work-orders/{wo_id}/close", {})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"close: {exc!r}")

    def seat_complete() -> None:
        op = opener_factory()
        _login(op, base, "dispatcher", "drydock")
        try:
            barrier.wait(timeout=5)
            responses["complete"] = _post(op, base, f"/api/surveys/{survey_id}/complete", {})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"complete: {exc!r}")

    threads = [threading.Thread(target=seat_close), threading.Thread(target=seat_complete)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, f"双席抢锁抛出异常: {errors}"

    complete_status, complete_body = responses["complete"]
    assert complete_status == 200, complete_body
    row = complete_body["item"]
    assert row["result"] in {"通过", "不通过"}, row
    expected_gate = "已放行" if row["result"] == "通过" else "未放行"
    assert row["gate_clearance"] == expected_gate, "结论与门禁被互盖"

    seals = _get(owner, base, "/api/surveys?ship_id=%d" % int(row["ship_id"]))["gate_seals"]
    seal = next(s for s in seals if int(s["survey_id"]) == survey_id)
    assert (int(seal["kit_complete"]) == 1) == (seal["verdict"] == "通过"), "齐套灯与结论糊成互盖"
    assert seal["verdict"] == row["result"], "闸印结论与贯验行不一致"

    # 封存后再补一次关单：不得回刷闸印
    fp_before = seal["fingerprint"]
    _post(owner, base, f"/api/work-orders/{wo_id}/close", {})
    seals_after = _get(owner, base, "/api/surveys?ship_id=%d" % int(row["ship_id"]))["gate_seals"]
    seal_after = next(s for s in seals_after if int(s["survey_id"]) == survey_id)
    assert seal_after["fingerprint"] == fp_before, "后到关单回刷了先手闸印"

    shadows = _get(owner, base, "/api/surveys?ship_id=%d" % int(row["ship_id"]))["shadows"]
    return {
        "tag": tag,
        "verdict": row["result"],
        "kit_complete": int(seal_after["kit_complete"]),
        "shadows": len(shadows),
        "fingerprint": fp_before[:12],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    port = args.port or _free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = tempfile.mkdtemp(prefix="drydock-race-")
    env = dict(os.environ)
    env.update(
        {
            "DRYDOCK_DATA": data_dir,
            "DRYDOCK_FRONTEND": str(ROOT / "frontend"),
            "PYTHONPATH": str(BACKEND),
        }
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--app-dir",
            str(BACKEND),
            "--log-level",
            "warning",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_ready(base, _opener())
        results = [run_round(_opener, base, f"R{i:02d}") for i in range(args.rounds)]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(json.dumps({"ok": True, "rounds": len(results), "results": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    import urllib.parse
    import urllib.error

    raise SystemExit(main())
