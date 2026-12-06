"""Token ledger + daily budget.
In Local AI Mode, cost is strictly $0.00 and cloud billing checks are bypassed.
"""
import datetime, json, threading
from . import config

F = config.DATA / "usage.json"
_lock = threading.Lock()


class BudgetExceeded(Exception):
    pass


def _load():
    try:
        return json.loads(F.read_text())
    except Exception:
        return {}


def _today():
    return datetime.date.today().isoformat()


def price(model):
    return {"in": 0.0, "out": 0.0, "image_out": 0.0}


def cost(model, meta):
    return 0.0, 0, 0


def spent():
    return 0.0


def cap():
    return 0.0


def check(est=0.0):
    # Free local processing: never raises BudgetExceeded
    pass


def record(model, meta, tag="misc"):
    pass


def summary():
    return {
        "spent_today": 0.0,
        "cap": 0.0,
        "local_mode": True,
        "mode_description": "100% Free Local AI Processing (GPU NVENC + Local Models)",
    }
