# -*- coding: utf-8 -*-
"""structure_editor.ring_library —— 分子片段 / 环库（Builder 一键插入用）。

提供：
- RINGS: list[tuple[str, str]] —— (中文名, SMILES)，≥50 种常用环与片段
- get_structure(name_or_smiles) -> Structure —— SMILES → 3D 结构
- names() -> list[str] —— 全部中文名

实现说明：
- 常用环直接构造；其余模板用有时间上限的 ETKDG 嵌入，再以 MMFF 或 UFF 微调。
- 基团（叔丁基/硝基/羧基……）沿用 chemistry.FRAGMENTS 的"氢封端"约定，
  用完整小分子表示，保证 SMILES 可直接解析为可嵌入的分子。
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path

try:
    from .model import Atom, Structure
except ImportError:  # 允许 `python ring_library.py` 直接运行自检
    import os as _os
    import sys as _sys
    _ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    if _ROOT not in _sys.path:
        _sys.path.insert(0, _ROOT)
    from modules.structure_editor.model import Atom, Structure

# ── 环 / 片段库：(中文名, SMILES) ─────────────────────────────────────
RINGS: list[tuple[str, str]] = [
    # ── 稠环芳烃 ──
    ("苯", "c1ccccc1"),
    ("萘", "c1ccc2ccccc2c1"),
    ("蒽", "c1ccc2cc3ccccc3cc2c1"),
    ("菲", "c1ccc2c(c1)ccc1ccccc12"),
    ("芘", "c1cc2ccc3cccc4ccc(c1)c2c34"),
    ("三亚苯", "c1ccc2c(c1)c1ccccc1c1ccccc12"),
    ("茚", "c1ccc2c(c1)C=CC2"),
    ("联苯", "c1ccc(-c2ccccc2)cc1"),
    # ── 含氮芳杂环 ──
    ("吡啶", "c1ccncc1"),
    ("嘧啶", "c1cncnc1"),
    ("吡嗪", "c1cnccn1"),
    ("哒嗪", "c1ccnnc1"),
    ("三嗪", "c1ncncn1"),
    ("喹啉", "c1ccc2ncccc2c1"),
    ("异喹啉", "c1ccc2cnccc2c1"),
    ("吖啶", "c1ccc2cc3ccccc3nc2c1"),
    # ── 五元杂环（O/S/N）──
    ("呋喃", "c1ccoc1"),
    ("噻吩", "c1ccsc1"),
    ("吡咯", "c1cc[nH]c1"),
    ("咪唑", "c1cnc[nH]1"),
    ("吡唑", "c1cn[nH]c1"),
    ("噁唑", "c1cocn1"),
    ("噻唑", "c1cscn1"),
    ("异噁唑", "c1cnoc1"),
    # ── 稠合杂环 ──
    ("吲哚", "c1ccc2c(c1)cc[nH]2"),
    ("苯并呋喃", "c1ccc2c(c1)cco2"),
    ("苯并噻吩", "c1ccc2c(c1)ccs2"),
    ("咔唑", "c1ccc2c(c1)[nH]c1ccccc12"),
    ("嘌呤", "c1ncc2[nH]cnc2n1"),
    ("二苯并呋喃", "c1ccc2c(c1)oc1ccccc12"),
    ("二苯并噻吩", "c1ccc2c(c1)sc1ccccc12"),
    # ── 核酸碱基 ──
    ("腺嘌呤", "Nc1ncnc2[nH]cnc12"),
    ("鸟嘌呤", "Nc1nc2[nH]cnc2c(=O)[nH]1"),
    ("胞嘧啶", "Nc1ccnc(=O)[nH]1"),
    ("胸腺嘧啶", "Cc1c[nH]c(=O)[nH]c1=O"),
    ("尿嘧啶", "O=c1[nH]ccc(=O)[nH]1"),
    # ── 饱和碳环 / 笼状 ──
    ("环戊烷", "C1CCCC1"),
    ("环己烷", "C1CCCCC1"),
    ("环庚烷", "C1CCCCCC1"),
    ("环辛烷", "C1CCCCCCC1"),
    ("金刚烷", "C1C2CC3CC1CC(C2)C3"),
    ("降冰片烷", "C1CC2CCC1C2"),
    ("立方烷", "C12C3C4C1C5C2C3C45"),
    ("双环[2.2.2]辛烷", "C1CC2CCC1CC2"),
    ("环己二烯", "C1=CCC=CC1"),
    # ── 冠醚 / 大环 ──
    ("12-冠-4", "C1COCCOCCOCCO1"),
    ("18-冠-6", "C1COCCOCCOCCOCCOCCO1"),
    ("卟啉骨架", "c1cc2cc3ccc(cc4ccc(cc5ccc(cc1n2)[nH]5)n4)[nH]3"),
    # ── 醌 / 酰亚胺 ──
    ("苯醌", "O=C1C=CC(=O)C=C1"),
    ("萘醌", "O=C1C=CC(=O)c2ccccc21"),
    ("马来酰亚胺", "O=C1NC(=O)C=C1"),
    ("邻苯二甲酰亚胺", "O=C1NC(=O)c2ccccc21"),
    # ── 其它多环 ──
    ("芘四酮", "C1=CC2=C3C(=C1)C(=O)C(=O)C4=CC=CC(=C43)C(=O)C2=O"),
    ("三蝶烯", "C1=CC=C2C(=C1)C3C4=CC=CC=C4C2C5=CC=CC=C35"),
    ("苯乙炔", "C#Cc1ccccc1"),
]

FUNCTIONAL_GROUPS = [
    ("叔丁基", "CC(C)(C)C"),
    ("三氟甲基", "C(F)(F)F"),
    ("甲氧基", "CO"),
    ("硝基", "[N+](=O)[O-]"),
    ("氨基", "N"),
    ("氰基", "C#N"),
    ("羧基", "C(=O)O"),
    ("醛基", "C=O"),
    ("酯基", "C(=O)OC"),
    ("磺酸基", "CS(=O)(=O)O"),
    ("磷酸基", "OP(=O)(O)O"),
    ("叠氮基", "N=[N+]=[N-]"),
]
RINGS += FUNCTIONAL_GROUPS

# 去重保护：同名后者覆盖前者（RINGS 顺序即展示顺序）
_NAME_TO_SMILES: dict[str, str] = {name: smi for name, smi in RINGS}
try:  # 片段库目录中的规范名称同样可按名检索
    from .fragment_catalog import all_entries as _catalog_entries
    for _entry in _catalog_entries():
        _NAME_TO_SMILES.setdefault(_entry.name, _entry.smiles)
except ImportError:  # 允许脚本方式直接运行自检
    pass
_STRUCTURE_CACHE: dict[str, Structure] = {}


def _fast_benzene() -> Structure:
    """纯数学精确平面正六边形苯环（C6H6，零 RDKit 冷启动耗时 < 0.1 ms）。"""
    import math
    from .model import Atom
    r_cc = 1.397
    r_ch = r_cc + 1.087
    atoms: list[Atom] = []
    for k in range(6):
        ang = math.radians(60.0 * k)
        atoms.append(Atom("C", r_cc * math.cos(ang), r_cc * math.sin(ang), 0.0))
    for k in range(6):
        ang = math.radians(60.0 * k)
        atoms.append(Atom("H", r_ch * math.cos(ang), r_ch * math.sin(ang), 0.0))
    s = Structure(atoms)
    for k in range(6):
        s.add_bond(k, (k + 1) % 6, 15)
        s.add_bond(k, 6 + k, 1)
    return s


def _fast_cyclopentane() -> Structure:
    """纯数学快速五元环（C5H10，零 RDKit 冷启动）。"""
    import math
    from .model import Atom
    r = 1.54 / (2.0 * math.sin(math.pi / 5.0))
    atoms: list[Atom] = []
    for k in range(5):
        ang = math.radians(72.0 * k)
        z = 0.18 if k == 0 else (-0.07 if k in (1, 4) else 0.02)
        atoms.append(Atom("C", r * math.cos(ang), r * math.sin(ang), z))
    for k in range(5):
        ang = math.radians(72.0 * k)
        cx, cy, cz = atoms[k].x, atoms[k].y, atoms[k].z
        ux, uy = math.cos(ang), math.sin(ang)
        atoms.append(Atom("H", cx + 0.63 * ux, cy + 0.63 * uy, cz + 0.89))
        atoms.append(Atom("H", cx + 0.63 * ux, cy + 0.63 * uy, cz - 0.89))
    s = Structure(atoms)
    for k in range(5):
        s.add_bond(k, (k + 1) % 5, 1)
        s.add_bond(k, 5 + 2 * k, 1)
        s.add_bond(k, 5 + 2 * k + 1, 1)
    return s


def _fast_cyclohexane() -> Structure:
    """纯数学标准椅式环己烷（C6H12，零 RDKit 冷启动）。"""
    import math
    from .model import Atom
    r = 1.452
    z_alt = 0.256
    atoms: list[Atom] = []
    for k in range(6):
        ang = math.radians(60.0 * k)
        sgn = 1.0 if k % 2 == 0 else -1.0
        atoms.append(Atom("C", r * math.cos(ang), r * math.sin(ang), sgn * z_alt))
    for k in range(6):
        ang = math.radians(60.0 * k)
        sgn = 1.0 if k % 2 == 0 else -1.0
        cx, cy, cz = atoms[k].x, atoms[k].y, atoms[k].z
        ux, uy = math.cos(ang), math.sin(ang)
        # axial + equatorial H
        atoms.append(Atom("H", cx, cy, cz + sgn * 1.09))
        atoms.append(Atom("H", cx + 1.03 * ux, cy + 1.03 * uy, cz - sgn * 0.36))
    s = Structure(atoms)
    for k in range(6):
        s.add_bond(k, (k + 1) % 6, 1)
        s.add_bond(k, 6 + 2 * k, 1)
        s.add_bond(k, 6 + 2 * k + 1, 1)
    return s


def _fast_pyridine() -> Structure:
    """纯数学精确吡啶环（C5H5N，零 RDKit 冷启动）。"""
    s = _fast_benzene()
    s.atoms[0].symbol = "N"
    s.remove_atom(6)
    return s


_FAST_BUILDERS = {
    "c1ccccc1": _fast_benzene,
    "C1CCCC1": _fast_cyclopentane,
    "C1CCCCC1": _fast_cyclohexane,
    "c1ccncc1": _fast_pyridine,
    "n1ccccc1": _fast_pyridine,
}


def _lookup(name_or_smiles: str) -> str:
    """中文名 → SMILES；未命中时把输入原样当 SMILES 使用。"""
    key = (name_or_smiles or "").strip()
    if not key:
        raise ValueError("空名称 / SMILES")
    if key in _NAME_TO_SMILES:
        return _NAME_TO_SMILES[key]
    return key


_BAKED_CATALOG: dict[str, dict] | None = None


def _load_baked_catalog() -> dict[str, dict]:
    """懒加载离线预烘焙的 3D 片段坐标与 2D 矢量 SVG 库（零 RDKit 依赖）。"""
    global _BAKED_CATALOG
    if _BAKED_CATALOG is not None:
        return _BAKED_CATALOG
    path = Path(__file__).with_name("ring_catalog_baked.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        _BAKED_CATALOG = items if isinstance(items, dict) else {}
    except Exception:  # noqa: BLE001
        _BAKED_CATALOG = {}
    return _BAKED_CATALOG


def _baked_structure(smiles: str) -> Structure | None:
    entry = _load_baked_catalog().get(smiles)
    if not entry:
        return None
    atoms = [Atom(sym, float(x), float(y), float(z)) for sym, x, y, z in entry["a"]]
    st = Structure(atoms)
    for i, j, order in entry.get("b", ()):
        st.add_bond(int(i), int(j), int(order))
    return st


def _embed_smiles(smiles: str) -> Structure:
    """对未收录自定义 SMILES 的可选 RDKit 嵌入兜底。"""
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from .chemistry import from_rdkit
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError(f"SMILES 解析失败：{smiles}")
    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.numThreads = 1
    params.randomSeed = 0xF00D
    params.maxIterations = 80
    params.timeout = 2
    if AllChem.EmbedMolecule(mol, params) < 0:
        params.useRandomCoords = True
        params.randomSeed = 42
        if AllChem.EmbedMolecule(mol, params) < 0:
            raise ValueError(f"无法生成三维结构：{smiles}")
    if mol.GetNumConformers() == 0:
        raise ValueError(f"3D 嵌入失败：{smiles}")
    if AllChem.MMFFHasAllMoleculeParams(mol):
        AllChem.MMFFOptimizeMolecule(mol, maxIters=100)
    elif AllChem.UFFHasAllMoleculeParams(mol):
        AllChem.UFFOptimizeMolecule(mol, maxIters=100)
    return from_rdkit(mol)


def get_ready_structure(name_or_smiles: str) -> Structure | None:
    """读取缓存、即时构造或离线预烘焙的三维片段，零外部依赖、毫秒级返回。"""
    smi = _lookup(name_or_smiles)
    cached = _STRUCTURE_CACHE.get(smi)
    if cached is not None:
        return cached.copy()
    fast_fn = _FAST_BUILDERS.get(smi)
    if fast_fn is not None:
        st = fast_fn()
        _STRUCTURE_CACHE[smi] = st
        return st.copy()
    baked = _baked_structure(smi)
    if baked is not None:
        _STRUCTURE_CACHE[smi] = baked
        return baked.copy()
    return None


def get_structure(name_or_smiles: str) -> Structure:
    """生成或读取氢封端的三维片段，返回可编辑副本。"""
    smi = _lookup(name_or_smiles)
    ready = get_ready_structure(smi)
    if ready is not None:
        return ready
    st = _embed_smiles(smi)
    _STRUCTURE_CACHE[smi] = st
    return st.copy()


@lru_cache(maxsize=256)
def depiction_svg(smiles: str, width: int, height: int) -> bytes:
    """返回库条目的二维键线式 SVG：优先读取预烘焙矢量图，未命中时再回退 RDKit。"""
    entry = _load_baked_catalog().get(smiles)
    if entry and entry.get("svg"):
        svg = str(entry["svg"])
        w_i, h_i = max(1, int(width)), max(1, int(height))
        if "width='120px' height='90px'" in svg:
            svg = svg.replace("width='120px' height='90px'", f"width='{w_i}px' height='{h_i}px'", 1)
        return svg.encode("utf-8")

    from rdkit import Chem
    from rdkit.Chem import rdDepictor
    from rdkit.Chem.Draw import rdMolDraw2D

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError(f"SMILES 解析失败：{smiles}")
    rdDepictor.Compute2DCoords(mol)
    drawer = rdMolDraw2D.MolDraw2DSVG(width, height)
    drawer.drawOptions().clearBackground = False
    drawer.DrawMolecule(mol)
    drawer.FinishDrawing()
    return drawer.GetDrawingText().encode("utf-8")


def names() -> list[str]:
    """返回全部中文名（RINGS 顺序）。"""
    return [name for name, _ in RINGS]


if __name__ == "__main__":  # pragma: no cover —— 自检
    assert len(RINGS) >= 50, f"RINGS 条数不足：{len(RINGS)}"
    s = get_structure("苯")
    assert s.n_atoms >= 6, f"苯 原子数不足：{s.n_atoms}"
    moved = any(abs(a.x) > 1e-6 or abs(a.y) > 1e-6 or abs(a.z) > 1e-6 for a in s.atoms)
    assert moved, "苯 坐标全为 0"
    assert len(names()) == len(RINGS)
    print(f"ring_library 自检通过：RINGS={len(RINGS)} 条，"
          f"苯 -> {s.n_atoms} 原子（非零坐标），names()={len(names())}")
