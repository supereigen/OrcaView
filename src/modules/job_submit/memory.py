# -*- coding: utf-8 -*-
"""job_submit.memory —— 输入文件计算参数记忆（参考 GaussView）与已有 .inp 完整配置还原。

支持两路自动恢复：
1. 记忆库恢复：对在 OrcaView 中编辑或生成过输入设置的 `.inp` 或任意结构/结果文件（`.xyz`/`.out`/`.molden` 等），
   将完整任务队列配置（含多步 `$new_job`、高级选项、手动微调文本）持久化至
   `%LOCALAPPDATA%/OrcaView/job_submit_memory.json`，再次打开同一文件时原样恢复；
2. 原始 `.inp` 解析恢复：首次打开外部已有的 `.inp` 文件（尚无历史记忆）时，自动深度解析其 `!` 路线、
   `%pal`、`%maxcore`、`%geom`、`%freq`、`%tddft`、`%cpcm`、`%scf`、`%irc`、`%neb`、`%sym` 及 `$new_job`
   多步配置，不重置回默认输入模板。
"""
from __future__ import annotations

import copy
import datetime
import json
import os
from pathlib import Path
import re
import tempfile

from .builder import DISPERSION_KEYWORDS, _ROUTE_NON_BASIS
from .data import (
    AUX_BASES, BASIS_FAMILIES, DEFAULT_BASIS, GRID_LEVELS, METHODS, TASKS,
    method_is_composite,
)
from .templates import strip_geometry_from_inp

_MAX_MEMORY_ITEMS = 300
from . import method_catalog as catalog
_METHOD_LOOKUP = {name.upper(): name for name, _ in METHODS}
_METHOD_LOOKUP.update(catalog.ALIASES)
_BASIS_LOOKUP = {name.upper(): name for _, names in BASIS_FAMILIES for name in names}
_AUX_LOOKUP = {name.upper(): name for name in AUX_BASES}
_GRID_LOOKUP = {g.upper(): g for g in GRID_LEVELS if g}
_TASK_KW_BY_KEY = {key: kw for _lbl, kw, key in TASKS}


from core.orca_syntax import uncomment

def default_memory_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    folder = Path(base) / "OrcaView"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "job_submit_memory.json"


def normalize_memory_key(file_path: str | Path | None) -> str:
    if not file_path:
        return ""
    try:
        return os.path.normcase(os.path.abspath(str(file_path)))
    except OSError:
        return str(file_path).strip().lower()


def _read_store(path: Path | None = None) -> dict[str, dict]:
    fp = Path(path) if path is not None else default_memory_path()
    if not fp.is_file():
        return {}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_store(store: dict[str, dict], path: Path | None = None) -> None:
    fp = Path(path) if path is not None else default_memory_path()
    fp.parent.mkdir(parents=True, exist_ok=True)
    # 按更新时间保留最近 _MAX_MEMORY_ITEMS 条，防止无限膨胀
    if len(store) > _MAX_MEMORY_ITEMS:
        ordered = sorted(
            store.items(),
            key=lambda kv: str((kv[1] or {}).get("updated_at") or ""),
            reverse=True,
        )[:_MAX_MEMORY_ITEMS]
        store = dict(ordered)
    tmp = fp.with_name(f"{fp.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, fp)


def sanitize_memory_state_for_atoms(state: dict | None, n_atoms: int) -> dict | None:
    """Clear geometry constraints on size changes, retaining atom rules for explicit review."""
    if not isinstance(state, dict):
        return None
    jobs = state.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        return None
    saved_n = int(state.get("n_atoms") or 0)
    out = copy.deepcopy(state)
    if saved_n > 0 and n_atoms > 0 and saved_n != n_atoms:
        out.pop("session_input", None)
        for job in out["jobs"]:
            if not isinstance(job, dict):
                continue
            job["constraints"] = []
            job["scan"] = None
            raw_cb = job.get("custom_basis") or []
            from .mixed_basis import atom_rule
            job["custom_basis"] = [dict(e, stale=True) if atom_rule(e) else e for e in raw_cb]
    return out


def load_file_job_memory(
    file_path: str | Path | None,
    *,
    n_atoms: int = 0,
    store_path: Path | None = None,
) -> dict | None:
    key = normalize_memory_key(file_path)
    if not key:
        return None
    entry = _read_store(store_path).get(key)
    return sanitize_memory_state_for_atoms(entry, n_atoms)


def save_file_job_memory(
    file_path: str | Path | None,
    state: dict,
    *,
    store_path: Path | None = None,
) -> None:
    save_job_memories([file_path],state,store_path=store_path)


def save_job_memories(paths,state,*,store_path=None):
    keys={normalize_memory_key(p) for p in paths if p}
    keys.discard("")
    if not keys or not isinstance(state,dict) or not state.get("jobs"):
        return
    store=_read_store(store_path)
    payload=copy.deepcopy(state)
    payload["updated_at"]=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for key in keys:
        store[key]=payload
    _write_store(store, store_path)


def clear_file_job_memory(
    file_path: str | Path | None,
    *,
    store_path: Path | None = None,
) -> None:
    key = normalize_memory_key(file_path)
    if not key:
        return
    store = _read_store(store_path)
    if key in store:
        store.pop(key, None)
        _write_store(store, store_path)


# ---------------------------------------------------------------- 外部 .inp 完整配置反向解析


_NESTED_SUBBLOCKS = frozenset({
    "constraints", "scan", "fragments", "connectfragments", "potential",
    "potentials", "ts_active_atoms", "hess_internal", "modify_internal",
    "newgto", "newauxgto", "newauxjgto", "newauxjkgto", "newcabsgto",
    "newecp", "rotate", "surface",
})


def _extract_block(section: str, block_name: str) -> tuple[str, str]:
    """从单步 .inp 文本中提取 `%block_name ... end` 内容（支持单行 end 与 Constraints/Scan/NewGTO 嵌套子块）。"""
    if "%"+block_name.casefold() not in section.casefold():
        return "",section
    start_re = re.compile(rf"^[ \t]*%{re.escape(block_name)}\b(.*)$", re.I)
    bodies: list[str] = []
    kept_lines: list[str] = []
    cur_body: list[str] = []
    depth = 0

    for raw_ln in section.splitlines(keepends=True):
        if not depth and not raw_ln.lstrip().startswith(("%","#")):
            kept_lines.append(raw_ln)
            continue
        code = uncomment(raw_ln).strip()
        if depth == 0:
            m = start_re.match(code)
            if not m:
                kept_lines.append(raw_ln)
                continue
            rest = m.group(1).strip()
            if re.search(r"(?i)\bend$", rest):
                inner = re.sub(r"(?i)\bend$", "", rest).strip()
                if inner:
                    bodies.append(inner)
            else:
                depth = 1
                cur_body = [rest + "\n"] if rest else []
        else:
            tokens = code.split()
            first_low = tokens[0].lower() if tokens else ""
            if first_low in _NESTED_SUBBLOCKS:
                cur_body.append(raw_ln)
                if not re.search(r"(?i)\bend$", code):
                    depth += 1
            elif first_low == "end" or (len(tokens) >= 2 and tokens[-1].lower() == "end"):
                depth -= 1
                if depth == 0:
                    if first_low != "end":
                        prefix = re.sub(r"(?i)\bend$", "", code).strip()
                        if prefix:
                            cur_body.append(prefix + "\n")
                    bodies.append("".join(cur_body).strip("\r\n"))
                    cur_body = []
                else:
                    cur_body.append(raw_ln)
            else:
                cur_body.append(raw_ln)

    if depth > 0 and cur_body:
        bodies.append("".join(cur_body).strip("\r\n"))
    return "\n".join(b for b in bodies if b), "".join(kept_lines)


def _route_tokens(section,cfg):
    route_tokens: list[str] = []
    saw_bang = False
    for raw in section.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#") and not saw_bang and not s.startswith("# <<<") and not s.startswith("# (Inherits"):
            if not cfg["title"]:
                cfg["title"] = s.lstrip("#").strip()
            continue
        if s.startswith("!"):
            saw_bang = True
            body = uncomment(s.lstrip("!")).strip()
            # Commas within a solvent name or Pople basis are significant.
            for tok in re.findall(r"(?:[^\s,()]|\([^()]*\))+", body):
                if tok:
                    route_tokens.append(tok)

    return route_tokens


def _parse_single_job_section(
    section: str,
    *,
    step_idx: int,
    default_charge: int = 0,
    default_mult: int = 1,
    default_nprocs: int = 16,
    default_maxcore: int = 1500,
) -> dict:
    two_step = bool(re.search(r"(?i)%compound\b",section) and re.search(r"(?i)\bWB97M\(2\)",section)
                    and re.search(r"(?i)ReadMOs\(1\)",section))
    if two_step:
        section = re.split(r"(?i)\bstep_?end\b",section)[0]
        section = re.sub(r"(?im)^\s*(?:%compound|new_?step)\s*$", "", section)
    cfg: dict = {
        "task": "sp",
        "task_keyword": "",
        "nroots": 10,
        "tda": False,
        "tddft_iroot": 0,
        "tddft_maxdim": 0,
        "tddft_triplets": False,
        "tddft_donto": False,
        "scan": None,
        "nprocs": default_nprocs,
        "maxcore": default_maxcore,
        "charge": default_charge,
        "mult": max(1, default_mult),
        "method": "B3LYP",
        "dispersion": "",
        "ref_type": "",
        "relativistic": "",
        "finite_nucleus": False,
        "pno_level": "",
        "basis": DEFAULT_BASIS,
        "ri_approx": "",
        "autoaux": False,
        "aux_basis": "",
        "aux_auto": False,
        "custom_basis": [],
        "title": "",
        "coord_mode": "xyz",
        "symmetry": "",
        "scf": "none",
        "scf_maxiter": 0,
        "scf_strategy": "",
        "scf_guess": "",
        "moinp_file": "",
        "broken_sym": "",
        "stability_check": False,
        "scf_custom": {},
        "opt": "none",
        "opt_custom": {},
        "opt_custom_overrides": [],
        "geom_maxiter": 0,
        "geom_maxstep": 0.0,
        "geom_trust": 0.0,
        "geom_step": "",
        "geom_update": "",
        "geom_coordsys": "",
        "geom_inhess": "",
        "geom_inhess_name": "",
        "geom_numhess": False,
        "optimize_hydrogens": False,
        "freeze_hydrogens": False,
        "hybrid_hess_atoms": "",
        "ts_mode": "",
        "recalc_hess": 0,
        "freq_temp": 298.15,
        "freq_pressure": 1.0,
        "freq_scale": 1.0,
        "freq_cutoff": 0.0,
        "freq_qrrho": "",
        "mass2016": False,
        "irc_maxiter": 0,
        "irc_direction": "",
        "irc_inithess": "",
        "neb_end_xyz": "",
        "neb_nimages": 0,
        "neb_preopt_ends": False,
        "def2j": False,
        "grid": "",
        "solvent_model": "",
        "solvent": "",
        "cpcm_epsilon": 0.0,
        "cpcm_refrac": 0.0,
        "cpcm_draco": False,
        "constraints": [],
        "print_level": "",
        "print_basis": False,
        "print_mos": False,
        "keep_dens": False,
        "output_aim": False,
        "pop_hirshfeld": False,
        "pop_chelpg": False,
        "pop_mayer": False,
        "pop_npa": False,
        "extra_keywords": "",
        "extra_blocks": "",
        "inherit_geometry": step_idx > 0,
    }

    # 1) 首行标题注释 + `!` 路线行 + 几何头电荷/多重度
    route_tokens = _route_tokens(section,cfg)

    m_geom = re.search(r"(?im)^[ \t]*\*[ \t]*(xyz|int|gzmt|xyzfile)[ \t]+([-+]?\d+)[ \t]+(\d+)", section)
    if m_geom:
        gkind = m_geom.group(1).lower()
        cfg["coord_mode"] = "int" if gkind in ("int", "gzmt") else "xyz"
        cfg["charge"] = int(m_geom.group(2))
        cfg["mult"] = max(1, int(m_geom.group(3)))
        if step_idx > 0:
            cfg["inherit_geometry"] = False

    # 2) 解析 `!` 关键词行
    task_flags: set[str] = set()
    task_words = []
    extra_kws: list[str] = []
    found_method = False
    found_basis = False
    ri_seen = ""
    has_def2j_aux = False

    named_basis = any(tok.upper() in _BASIS_LOOKUP for tok in route_tokens)
    for tok in route_tokens:
        up = tok.upper()
        # 溶剂模型 CPCM(Water) / SMD(Water)
        m_solv = re.match(r"^(CPCM|SMD)\((.+)\)$", tok, re.I)
        if m_solv:
            cfg["solvent_model"] = m_solv.group(1).upper()
            cfg["solvent"] = m_solv.group(2).strip()
            continue
        # PAL8
        m_pal = re.match(r"^PAL(\d+)$", up)
        if m_pal:
            cfg["nprocs"] = max(1, int(m_pal.group(1)))
            continue
        libxc = re.fullmatch(r"LIBXC\(([^()]+)\)",up)
        if libxc and libxc[1] in _METHOD_LOOKUP:
            cfg["libxc"] = True
            up = libxc[1]
        if up in ("RPAC","ROCIS") and found_method:
            cfg["reference_method"] = cfg["method"]
            cfg["method"] = "RI-RPA" if up=="RPAC" else "ROCIS/DFT"
            continue
        # 方法（含复合方法及带色散后缀的泛函）
        if not found_method:
            if up in _METHOD_LOOKUP:
                cfg["method"] = _METHOD_LOOKUP[up]
                found_method = True
                continue
            base, _, suf = tok.rpartition("-")
            if base.upper() in _METHOD_LOOKUP and suf.upper() in DISPERSION_KEYWORDS:
                cfg["method"] = _METHOD_LOOKUP[base.upper()]
                if not method_is_composite(cfg["method"]):
                    cfg["dispersion"] = suf.upper()
                found_method = True
                continue
        if up in DISPERSION_KEYWORDS:
            cfg["dispersion"] = up
            continue
        if up in ("RKS", "UKS", "ROKS", "RHF", "UHF", "ROHF"):
            cfg["ref_type"] = up
            continue
        if up in ("OPT", "OPTTS", "COPT", "L-OPT", "L-OPTH", "SCANTS", "CI-OPT", "OPTCI", "OPTMECP",
                  "FREQ", "ANFREQ", "NUMFREQ", "IRC", "NEB-TS", "NEB-CI", "NEB", "NMR", "GOAT", "SP"):
            task_flags.add(up)
            task_words.append(tok)
            continue
        if up in ("LOOSESCF", "NORMALSCF", "TIGHTSCF", "VERYTIGHTSCF", "EXTREMESCF"):
            cfg["scf"] = {
                "LOOSESCF": "LooseSCF", "NORMALSCF": "NormalSCF", "TIGHTSCF": "TightSCF",
                "VERYTIGHTSCF": "VeryTightSCF", "EXTREMESCF": "ExtremeSCF",
            }[up]
            continue
        if up in ("SMARTSCF", "SMARTSCF(AH)", "SMARTSCF(BFGS)", "SLOWCONV", "VERYSLOWCONV", "KDIIS", "SOSCF", "NOSOSCF", "TRAH", "AUTOTRAH", "NOTRAH"):
            cfg["scf_strategy"] = {
                "SMARTSCF": "SmartSCF", "SMARTSCF(AH)": "SmartSCF(AH)", "SMARTSCF(BFGS)": "SmartSCF(BFGS)",
                "SLOWCONV": "SlowConv", "VERYSLOWCONV": "VerySlowConv", "KDIIS": "KDIIS",
                "SOSCF": "SOSCF", "NOSOSCF": "NoSOSCF", "TRAH": "TRAH",
                "AUTOTRAH": "AutoTRAH", "NOTRAH": "NoTRAH",
            }[up]
            continue
        if up == "NOAUTOSTART":
            cfg["scf_guess"] = "NoAutoStart"
            continue
        if up == "MOREAD":
            cfg["scf_guess"] = "MORead"
            continue
        if up in ("LOOSEOPT", "TIGHTOPT", "VERYTIGHTOPT"):
            cfg["opt"] = {"LOOSEOPT": "LooseOpt", "TIGHTOPT": "TightOpt", "VERYTIGHTOPT": "VeryTightOpt"}[up]
            continue
        if up in ("NORMALOPT",):
            cfg["opt"] = "none"
            continue
        if up in _GRID_LOOKUP:
            cfg["grid"] = _GRID_LOOKUP[up]
            continue
        if up in ("ZORA", "DKH2", "X2C", "DLU-X2C"):
            cfg["relativistic"] = up
            continue
        if up == "FINITENUCLEUS":
            cfg["finite_nucleus"] = True
            continue
        if up in ("LOOSEPNO", "NORMALPNO", "TIGHTPNO", "VERYTIGHTPNO"):
            cfg["pno_level"] = {
                "LOOSEPNO": "LoosePNO", "NORMALPNO": "NormalPNO",
                "TIGHTPNO": "TightPNO", "VERYTIGHTPNO": "VeryTightPNO",
            }[up]
            continue
        if up in ("RIJCOSX", "RI-J", "RIJONX", "RIJK", "NORI"):
            ri_seen = "RI-J" if up == "RI-J" else up
            continue
        if up == "DEF2/J":
            has_def2j_aux = True
            continue
        if up == "AUTOAUX":
            cfg["autoaux"] = True
            continue
        if up in _AUX_LOOKUP:
            cfg["aux_basis"] = _AUX_LOOKUP[up]
            continue
        if up == "USESYM":
            cfg["symmetry"] = "UseSym"
            continue
        if up == "MASS2016":
            cfg["mass2016"] = True
            continue
        if up == "STABILITYANALYSIS":
            cfg["stability_check"] = True
            continue
        if up in ("MINIPRINT", "NORMALPRINT", "LARGEPRINT"):
            cfg["print_level"] = {
                "MINIPRINT": "MiniPrint", "NORMALPRINT": "NormalPrint", "LARGEPRINT": "LargePrint",
            }[up]
            continue
        if up == "PRINTBASIS":
            cfg["print_basis"] = True
            continue
        if up == "PRINTMOS":
            cfg["print_mos"] = True
            continue
        if up == "KEEPDENS":
            cfg["keep_dens"] = True
            continue
        if up == "AIM":
            cfg["output_aim"] = True
            continue
        if up == "HIRSHFELD":
            cfg["pop_hirshfeld"] = True
            continue
        if up == "CHELPG":
            cfg["pop_chelpg"] = True
            continue
        if up == "MAYER":
            cfg["pop_mayer"] = True
            continue
        if up == "NPA":
            cfg["pop_npa"] = True
            continue
        if not found_basis and (up in _BASIS_LOOKUP or (
                not named_basis and up not in _ROUTE_NON_BASIS and "(" not in tok)):
            cfg["basis"] = _BASIS_LOOKUP.get(up, tok)
            found_basis = True
            continue
        if not found_method and up in _METHOD_LOOKUP:
            cfg["method"] = _METHOD_LOOKUP[up]
            found_method = True
            continue
        extra_kws.append(tok)

    if method_is_composite(cfg["method"]):
        cfg["basis"] = ""
    if ri_seen == "RIJCOSX" and has_def2j_aux:
        cfg["def2j"] = True
        cfg["ri_approx"] = ri_seen
        cfg["aux_basis"] = "def2/J"
    else:
        if ri_seen:
            cfg["ri_approx"] = ri_seen
        if has_def2j_aux:
            cfg["aux_basis"] = "def2/J"

    # 3) 解析 `%` 块
    work = re.sub(r"(?m)^([ \t]*)%[ \t]+(?=[a-zA-Z])",r"\1%",section)
    code=uncomment(work)
    m_pal_inline = re.search(r"(?is)%pal\b[\s\S]*?\bnprocs(?:_world)?(?:\s*=\s*|\s+)(\d+)\b[\s\S]*?\bend\b", code)
    if m_pal_inline:
        cfg["nprocs"] = max(1, int(m_pal_inline.group(1)))
        work = re.sub(r"(?is)^[ \t]*%pal\b[\s\S]*?\bend\b[ \t]*\r?\n?", "", work, flags=re.M)

    code=uncomment(work)
    m_mc = re.search(r"(?im)^[ \t]*%maxcore\s+(\d+)[ \t]*\r?\n?", code)
    if m_mc:
        cfg["maxcore"] = max(128, int(m_mc.group(1)))
        work = re.sub(r"(?im)^[ \t]*%maxcore\s+\d+[ \t]*\r?\n?", "", work)

    m_mo = re.search(r'(?im)^[ \t]*%moinp\s+"([^"]+)"[ \t]*\r?\n?', work)
    if m_mo:
        cfg["moinp_file"] = m_mo.group(1).strip()
        if not cfg["scf_guess"]:
            cfg["scf_guess"] = "MORead"
        work = re.sub(r'(?im)^[ \t]*%moinp\s+"[^"]+"[ \t]*\r?\n?', "", work)

    body, remainder = _extract_block(work,"method")
    if re.search(r"(?i)\bDFTRPAC\s+true\b",body):
        if cfg["method"]!="RI-RPA":
            cfg["reference_method"]=cfg["method"]
            cfg["method"]="RI-RPA"
        cfg["rpa_extra"]=re.sub(r"(?i)\bDFTRPAC\s+true\b","",body).strip()
        work=remainder
    if cfg["method"] in catalog.ACTIVE:
        body, work = _extract_block(work,"casscf")
        for tag,key in (("nel","active_electrons"),("norb","active_orbitals")):
            found = re.search(rf"(?i)\b{tag}\s+(\d+)",body)
            if found:
                cfg[key] = int(found[1])
                body=body[:found.start()]+body[found.end():]
        cfg["cas_extra"] = body.strip()
    if cfg["method"] in catalog.EXCITED:
        task_flags.add("TDDFT")
        body,work = _extract_block(work,"rocis" if cfg["method"].startswith("ROCIS") else "mdci")
        found = re.search(r"(?i)\bnroots\s+(\d+)",body)
        if found:
            cfg["nroots"]=int(found[1])
            body=body[:found.start()]+body[found.end():]
        cfg["excited_extra"]=re.sub(r"(?i)\b(?:dogenrocis\s+false|dodftcis\s+true)\b","",body).strip()
    tddft_body, work = _extract_block(work, "tddft")
    if tddft_body.strip():
        if not task_flags or task_flags == {"SP"}:
            task_flags.add("TDDFT")
        m_nr = re.search(r"\bNRoots\s+(\d+)", tddft_body, re.I)
        if m_nr:
            cfg["nroots"] = max(1, int(m_nr.group(1)))
        m_tda = re.search(r"\bTDA\s+(true|false)", tddft_body, re.I)
        if m_tda:
            cfg["tda"] = (m_tda.group(1).lower() == "true")
        m_ir = re.search(r"\bIRoot\s+(\d+)", tddft_body, re.I)
        if m_ir:
            cfg["tddft_iroot"] = int(m_ir.group(1))
        m_md = re.search(r"\bMaxDim\s+(\d+)", tddft_body, re.I)
        if m_md:
            cfg["tddft_maxdim"] = int(m_md.group(1))
        if re.search(r"\bTriplets\s+true\b", tddft_body, re.I):
            cfg["tddft_triplets"] = True
        if re.search(r"\bDoNTO\s+true\b", tddft_body, re.I):
            cfg["tddft_donto"] = True

        # Keep every TD directive not explicitly represented by a control.
        # A simultaneous Opt/Freq job still needs this block in its entirety.
        if task_flags - {"TDDFT", "SP"}:
            cfg["tddft_block"] = tddft_body.strip()
        else:
            residue = re.sub(
                r"(?i)\b(?:nroots|iroot|maxdim)\s+\d+\b|\btda\s+(?:true|false)\b|\b(?:triplets|donto)\s+true\b",
                "",
                tddft_body,
            )
            cfg["tddft_extra"] = "\n".join(ln.strip() for ln in residue.splitlines() if ln.strip())
    geom_body, work = _extract_block(work, "geom")
    if geom_body.strip():
        m_mi = re.search(r"\bMaxIter\s+(\d+)", geom_body, re.I)
        if m_mi:
            cfg["geom_maxiter"] = int(m_mi.group(1))
        m_ms = re.search(r"\bMaxStep\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", geom_body, re.I)
        if m_ms:
            cfg["geom_maxstep"] = float(m_ms.group(1))
        m_tr = re.search(r"\bTrust\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", geom_body, re.I)
        if m_tr:
            cfg["geom_trust"] = float(m_tr.group(1))
        m_cs = re.search(r"\bcoordsys\s+(redundant|cartesian)\b", geom_body, re.I)
        if m_cs:
            cfg["geom_coordsys"] = m_cs.group(1).lower()
        m_st = re.search(r"\bStep\s+(rfo|prfo|qn)\b", geom_body, re.I)
        if m_st:
            cfg["geom_step"] = m_st.group(1).lower()
        m_up = re.search(r"\bUpdate\s+(BFGS|Bofill|Powell)\b", geom_body, re.I)
        if m_up:
            val_u = m_up.group(1).lower()
            cfg["geom_update"] = {"bfgs": "BFGS", "bofill": "Bofill", "powell": "Powell"}[val_u]
        if re.search(r"\bCalc_Hess\s+true\b", geom_body, re.I):
            cfg["geom_inhess"] = "calc_hess"
        else:
            m_ih = re.search(r"\bInHess\s+(\S+)", geom_body, re.I)
            if m_ih:
                cfg["geom_inhess"] = m_ih.group(1)
            m_ihn = re.search(r'\bInHessName\s+"([^"]+)"', geom_body, re.I)
            if m_ihn:
                cfg["geom_inhess_name"] = m_ihn.group(1)
        if re.search(r"\bNumHess\s+true\b", geom_body, re.I):
            cfg["geom_numhess"] = True
        m_rh = re.search(r"\bRecalc_Hess\s+(\d+)", geom_body, re.I)
        if m_rh:
            cfg["recalc_hess"] = int(m_rh.group(1))
        if re.search(r"\boptimizeHydrogens\s+true\b", geom_body, re.I):
            cfg["optimize_hydrogens"] = True
        if re.search(r"\bfreezeHydrogens\s+true\b", geom_body, re.I):
            cfg["freeze_hydrogens"] = True
        opt_custom: dict[str, float] = {}
        overrides: list[str] = []
        for key, kw in (("energy", "TolE"), ("maxgrad", "TolMaxG"), ("rmsgrad", "TolRMSG"),
                        ("maxstep", "TolMaxD"), ("rmsstep", "TolRMSD")):
            m_tol = re.search(rf"\b{kw}\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", geom_body, re.I)
            if m_tol:
                opt_custom[key] = float(m_tol.group(1))
                overrides.append(key)
        if opt_custom:
            cfg["opt_custom"] = opt_custom
            cfg["opt_custom_overrides"] = overrides
            if cfg["opt"] == "none":
                cfg["opt"] = "custom"
        m_con = re.search(r"(?is)\bConstraints\b(.*?)\bend\b", geom_body)
        if m_con:
            cons = [ln.strip() for ln in m_con.group(1).splitlines() if ln.strip().startswith("{")]
            cfg["constraints"] = cons

    freq_body, work = _extract_block(work, "freq")
    if freq_body.strip():
        m_t = re.search(r"\bTemp\s+([-+]?\d*\.?\d+)", freq_body, re.I)
        if m_t:
            cfg["freq_temp"] = float(m_t.group(1))
        m_p = re.search(r"\bPressure\s+([-+]?\d*\.?\d+)", freq_body, re.I)
        if m_p:
            cfg["freq_pressure"] = float(m_p.group(1))
        m_sc = re.search(r"\bScale\s+([-+]?\d*\.?\d+)", freq_body, re.I)
        if m_sc:
            cfg["freq_scale"] = float(m_sc.group(1))
        m_qr = re.search(r"\bQuasiRRHO\s+(true|false)", freq_body, re.I)
        if m_qr:
            cfg["freq_qrrho"] = m_qr.group(1).lower()
        m_cf = re.search(r"\bCutOffFreq\s+([-+]?\d*\.?\d+)", freq_body, re.I)
        if m_cf:
            cfg["freq_cutoff"] = float(m_cf.group(1))

    cpcm_body, work = _extract_block(work, "cpcm")
    if cpcm_body.strip():
        if re.search(r"\bsmd\s+true\b", cpcm_body, re.I):
            cfg["solvent_model"] = "SMD"
            m_smd = re.search(r'\bSMDsolvent\s+"([^"]+)"', cpcm_body, re.I)
            if m_smd:
                cfg["solvent"] = m_smd.group(1)
        elif not cfg["solvent_model"]:
            cfg["solvent_model"] = "CPCM"
        m_ep = re.search(r"\bepsilon\s+([-+]?\d*\.?\d+)", cpcm_body, re.I)
        if m_ep:
            cfg["cpcm_epsilon"] = float(m_ep.group(1))
        m_rf = re.search(r"\brefrac\s+([-+]?\d*\.?\d+)", cpcm_body, re.I)
        if m_rf:
            cfg["cpcm_refrac"] = float(m_rf.group(1))
        if re.search(r"\bdraco\s+true\b", cpcm_body, re.I):
            cfg["cpcm_draco"] = True

    scf_body, work = _extract_block(work, "scf")
    if scf_body.strip():
        from .keyword_parameters import read_parameters
        read_parameters(scf_body, cfg, extra_kws)
        for name, key in (("TolE","etol"), ("TolRMSP","rtol"), ("TolG","diis"), ("TolMaxP","extra")):
            tol = re.search(rf"(?i)\b{name}\s+(\d*\.?\d+(?:[DE][-+]?\d+)?)", scf_body)
            if tol:
                cfg["scf_custom"][key] = float(tol[1].upper().replace("D", "E"))
                cfg["scf"] = "custom"
        m_smi = re.search(r"\bMaxIter\s+(\d+)", scf_body, re.I)
        if m_smi:
            cfg["scf_maxiter"] = int(m_smi.group(1))
        m_gs = re.search(r"\bGuess\s+(PModel|PAtom|Hueckel|OneElec)\b", scf_body, re.I)
        if m_gs:
            g_low = m_gs.group(1).lower()
            cfg["scf_guess"] = {
                "pmodel": "PModel", "patom": "PAtom", "hueckel": "Hueckel", "oneelec": "OneElec",
            }[g_low]
        m_bs = re.search(r"\bBrokenSym\s+([^\s\r\n]+)", scf_body, re.I)
        if m_bs:
            cfg["broken_sym"] = m_bs.group(1).strip()

    irc_body, work = _extract_block(work, "irc")
    if irc_body.strip():
        m_imi = re.search(r"\bMaxIter\s+(\d+)", irc_body, re.I)
        if m_imi:
            cfg["irc_maxiter"] = int(m_imi.group(1))
        m_id = re.search(r"\bDirection\s+(forward|backward|both)\b", irc_body, re.I)
        if m_id and m_id.group(1).lower() != "both":
            cfg["irc_direction"] = m_id.group(1).lower()
        m_iih = re.search(r"\bInitHess\s+(calc_anfreq|calc_numfreq|read)\b", irc_body, re.I)
        if m_iih:
            cfg["irc_inithess"] = m_iih.group(1).lower()

    neb_body, work = _extract_block(work, "neb")
    if neb_body.strip():
        m_end = re.search(r'\bNEB_End_XYZFile\s+"([^"]+)"', neb_body, re.I)
        if m_end:
            cfg["neb_end_xyz"] = m_end.group(1)
        m_ni = re.search(r"\bNImages\s+(\d+)", neb_body, re.I)
        if m_ni:
            cfg["neb_nimages"] = int(m_ni.group(1))
        if re.search(r"\bPreOpt_Ends\s+true\b", neb_body, re.I):
            cfg["neb_preopt_ends"] = True

    sym_body, work = _extract_block(work, "sym")
    if sym_body.strip():
        m_sy = re.search(r"\bSym\s+(\S+)", sym_body, re.I)
        if m_sy:
            cfg["symmetry"] = m_sy.group(1)

    # 收集其余未知 `%` 块保留到 extra_blocks
    from .mixed_basis import read_section
    cfg["custom_basis"], work = read_section(work)
    cleaned_no_geom = strip_geometry_from_inp(work)
    leftover_blocks: list[str] = []
    for ln in cleaned_no_geom.splitlines():
        st = ln.strip()
        if not st or st.startswith("!") or st.startswith("#") or st.lower().startswith("$new_job"):
            continue
        leftover_blocks.append(ln)
    if leftover_blocks:
        cfg["extra_blocks"] = re.sub(r"(?im)^%basis\s+end\s*$", "", "\n".join(leftover_blocks)).strip()

    # 4) 判定任务类型键
    has_freq = bool({"FREQ", "ANFREQ"} & task_flags)
    if "OPTTS" in task_flags and has_freq:
        tk = "opttsfreq"
    elif "OPT" in task_flags and "NUMFREQ" in task_flags:
        tk = "optnumfreq"
    elif "OPT" in task_flags and has_freq:
        tk = "optfreq"
    elif "OPTTS" in task_flags:
        tk = "optts"
    elif "SCANTS" in task_flags:
        tk = "scants"
    elif "CI-OPT" in task_flags or "OPTCI" in task_flags:
        tk = "optci"
    elif "OPTMECP" in task_flags:
        tk = "optmecp"
    elif "COPT" in task_flags:
        tk = "copt"
    elif "L-OPT" in task_flags:
        tk = "lopt"
    elif "L-OPTH" in task_flags:
        tk = "lopth"
    elif "OPT" in task_flags:
        tk = "scan" if "Scan" in geom_body else "opt"
    elif "NUMFREQ" in task_flags:
        tk = "numfreq"
    elif has_freq:
        tk = "freq"
    elif "IRC" in task_flags:
        tk = "irc"
    elif "NEB-CI" in task_flags:
        tk = "nebci"
    elif {"NEB-TS", "NEB"} & task_flags:
        tk = "neb"
    elif "NMR" in task_flags:
        tk = "nmr"
    elif "GOAT" in task_flags:
        tk = "goat"
    elif "TDDFT" in task_flags:
        tk = "tddft"
    else:
        tk = "sp"

    cfg["task"] = tk
    cfg["task_keyword"] = _TASK_KW_BY_KEY.get(tk, "")
    represented = set(cfg["task_keyword"].upper().split())
    for word in task_words:
        if word.upper() not in represented and word.upper() not in {"SP", "ANFREQ"}:
            extra_kws.append(word)
    cfg["extra_keywords"] = " ".join(dict.fromkeys(extra_kws))
    if two_step:
        cfg.update(method="WB97M(2)", task="sp", task_keyword="",dispersion="")
    if re.search(r"(?im)^\s*# ORCAVIEW-DRAFT PM6", section):
        cfg.update(method="PM6",basis="")
    return cfg


def parse_inp_to_jobs(
    inp_text: str,
    *,
    default_nprocs: int = 16,
    default_maxcore: int = 1500,
    step_cache=None,
) -> list[dict]:
    """将完整 `.inp` 文件（含单任务或多步 `$new_job`）解析为 `JobSubmitDialog._jobs` 列表。"""
    text = (inp_text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    raw_sections = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*\n?", text)
    jobs: list[dict] = []
    cur_q, cur_m = 0, 1
    cur_np, cur_mc = default_nprocs, default_maxcore
    import copy
    if step_cache is not None:
        for n in tuple(step_cache):
            if n>=len(raw_sections):
                del step_cache[n]
    for idx, sec in enumerate(raw_sections):
        if not sec.strip():
            continue
        key=(sec,cur_q,cur_m,cur_np,cur_mc)
        cached=step_cache.get(idx) if step_cache is not None else None
        if cached and cached[0]==key:
            job=copy.deepcopy(cached[1])
        else:
            job = _parse_single_job_section(
                sec, step_idx=idx, default_charge=cur_q, default_mult=cur_m,
                default_nprocs=cur_np, default_maxcore=cur_mc)
            if step_cache is not None:
                step_cache[idx]=(key,copy.deepcopy(job))
        cur_q = int(job["charge"])
        cur_m = int(job["mult"])
        cur_np = int(job["nprocs"])
        cur_mc = int(job["maxcore"])
        jobs.append(job)
    return jobs
