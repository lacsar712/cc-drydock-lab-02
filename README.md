# cc-drydock-lab · 坞检台

**领域**：其他垂类 · 其他（船舶坞修适航）  
**题号前缀**：`drydock-*`  
**端口**：12920  
**栈**：Starlette + Uvicorn + SQLite；多 HTML 真翻页 + 左侧钢蓝导航轨

## 主链（中文 UI）

船名册 → 进坞申请 → 船体测厚 → 缺陷分级 → 修复工单 → 适航放行证（草案/正式，正式签发作废草案）→ 扣留匣 → 出坞贯验

## A级工单贯验闸（骨签 drydock-02）

**事故**：远航十八有一条 A 级已确认缺陷、无任何齐套工单，却闯过贯验双绿；
后到关单覆盖先手齐套灯。

**裁定**：正式贯验链与旁影链拆开，只取「坞检快照表吞齐套闸印并拒回刷」这一落点。

- 正式读集：`a_gate_seals`（`seal_kind='official'`），一个贯验单只封一次；
  SQLite 触发器 `a_gate_seals_block_update/_delete` 拒回刷，后到写一律中止。
- 旁影单列：`a_gate_shadows`（`is_authoritative=0`），只记缺工单硬闯影，
  永不进入正式读集与总览；对账页单独成栏。
- 分栏原则：`kit_complete`（齐套灯）与 `verdict`（结论）逐列分离，
  工单页、缺陷页、贯验页均不得糊成单绿灯。
- 同事务锁：`db.connect()` 以 `BEGIN IMMEDIATE` + `busy_timeout=10000` 串行化，
  关单与贯验同窗不再互盖。

**三处独立防线**（不得只靠进坞申请单点救三红）：

| 落点 | 防线 |
|------|------|
| `repair_ticket` | A级齐套看板单列齐套灯；跨船挂单拒绝 |
| `exit_survey` | 同事务重算齐套 → 封正式闸印 → 缺工单 A 级写旁影 |
| `defect_triage` | 缺陷台账 `kit_light` 单列，A级无工单即显「未齐套」 |
| `dock_intake` | 仅同键复核，不代替上述三处 |

**回归**：

```bash
python -m pytest tests/test_dd_f02_a.py tests/test_dd_f02_b.py \
                 tests/test_dd_f02_c.py tests/test_dd_f02_d.py
python scripts/race_dd_wo_exit_02.py --rounds 5
```

## 账号

| 用户名 | 密码 | 权限 |
|--------|------|------|
| dispatcher | drydock | 写库 |
| observer | drydock | 只读 |

## 启动

```powershell
cd claude-workspace/cc-drydock-lab
docker compose up -d --build
```

登录：http://127.0.0.1:12920/login

## 自检

```powershell
cd claude-workspace/scripts
python _baseline_thickness.py cc-drydock-lab
python _smoke_lab_access.py --dir ../cc-drydock-lab
```

## 外部设备占位

- `GET/POST /api/stubs/ultrasonic-gauge` → 501
- `GET/POST /api/stubs/dock-gate-plc` → 501

## 目录

- `backend/` Starlette 路由、services、seed、db
- `frontend/` 多页 HTML + `js/pages/*.js`
- `tests/` 主链与 seed 单测