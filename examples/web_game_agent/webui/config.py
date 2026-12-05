#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
webui/config.py —— 本地配置（账号、目标活跃度、定时任务）

存在 webui/config.json，仅本机可读。
用户明确要求：账号密码允许存本地。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = HERE / "config.json"
LOCK = threading.Lock()

DEFAULT = {
    "accounts": [],          # [{"name": "1号", "account": "xxx", "password": "xxx"}]
    "current": "",           # 当前选中的账号名
    "target": 120,
    "schedule": {
        "enabled": False,
        "times": ["08:00"],  # HH:MM 列表
        "account": "",       # 用哪个账号跑（空=当前）
    },
}


def _merge(base: dict, data: dict) -> dict:
    out = dict(base)
    for k, v in (data or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    with LOCK:
        if not CFG.exists():
            return json.loads(json.dumps(DEFAULT))
        try:
            data = json.loads(CFG.read_text(encoding="utf-8"))
        except Exception:
            return json.loads(json.dumps(DEFAULT))
        return _merge(DEFAULT, data)


def save(cfg: dict) -> dict:
    cfg = _merge(DEFAULT, cfg)
    with LOCK:
        CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def find_account(name_or_user: str) -> dict | None:
    cfg = load()
    for a in cfg["accounts"]:
        if a.get("name") == name_or_user or a.get("account") == name_or_user:
            return a
    return None
