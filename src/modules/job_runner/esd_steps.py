"""ESD calculation markers for the incremental monitor."""

import re
from core.i18n import tr

TASK = {"ABS": "esd_abs", "FLUOR": "fluorescence", "PHOSP": "phosphorescence"}
STEPS = (
    tr("读取 Hessian", _lang="zh_CN"),
    tr("计算相关函数", _lang="zh_CN"),
    tr("傅里叶变换", _lang="zh_CN"),
    tr("写入光谱", _lang="zh_CN"),
)
PATTERNS = ("GROUND STATE HESSIAN", "CORRELATION FUNCTION", "FOURIER TRANSFORM", "SPECTRUM WAS SAVED")


def observe(state, line, upper):
    if "REQUESTED CALCULATION" in upper or "RATE CONSTANT IS" in upper or "SPECTRUM WAS SAVED" in upper:
        for k, name in (("ABS", "ABSORPTION"), ("PHOSP", "PHOSPHORESCENCE"), ("FLUOR", "FLUORESCENCE")):
            if name in upper:
                state["kind"] = k
    if "ORCA EXCITED STATE DYNAMICS" in upper:
        state["started"] = True
    if not state:
        return
    for i, token in enumerate(PATTERNS):
        if token not in upper:
            continue
        if i == 3:
            match = re.search(r"(?i)\bsaved\s+(?:in|to)\s+[\"']?(.+?\.spectrum(?:\.root\d+)?)", line)
            if not match:
                return
            state["file"] = match[1]
        state["stage"] = max(state.get("stage", -1), i)
        if "DONE" in upper or i == 3 or "LAST ELEMENT" in upper:
            state["done"] = max(state.get("done", -1), i)
        break
