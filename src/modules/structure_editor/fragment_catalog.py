# -*- coding: utf-8 -*-
"""modules.structure_editor.fragment_catalog —— 片段库目录（命名、分类、顺序与默认连接位点的唯一事实来源）。

约定：
- 每个条目以「氢封端」的完整小分子表示（如甲基 = CH4、甲氧基 = CH3OH），放置时移除连接位点上的一个氢后成键；
- ``site`` 为模板中连接位点原子的序号（按 SMILES 中重原子出现顺序计数，三维模板重原子顺序与之一致）；
- 分类与顺序按常见建模习惯组织：常用 → 环系 → 取代基 → 生物分子 → 配体与大环；
- 名称采用规范中文化学名，``en`` 为英文名（用于检索与提示）。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FragmentEntry:
    name: str
    en: str
    smiles: str
    site: object = 0   # 模板原子序号；("ring", k) 表示第 k 个平面环的环中心（η 配位）
    depict: str = ""  # 二维预览专用 SMILES（模板需加氢封端而显示不宜时使用，如硝基）

    @property
    def key(self) -> str:
        """条目身份键：名称 + 模板 + 默认位点（同一模板的不同命名或位点，如苯 / 苯基、正丙基 / 异丙基，各自独立）。"""
        return f"{self.name}|{self.smiles}#{self.site}"


@dataclass(frozen=True)
class FragmentCategory:
    key: str
    label: str
    entries: tuple[FragmentEntry, ...]


def _e(name: str, en: str, smiles: str, site: object = 0, depict: str = "") -> FragmentEntry:
    return FragmentEntry(name, en, smiles, site, depict)


_BENZENE = _e("苯", "Benzene", "c1ccccc1")
_PYRIDINE = _e("吡啶", "Pyridine (4-yl)", "n1ccccc1", 3)
_CYCLOHEXANE = _e("环己烷", "Cyclohexane", "C1CCCCC1")
_NAPHTHALENE = _e("萘", "Naphthalene", "c1ccc2ccccc2c1")
_METHYL = _e("甲基", "Methyl", "C")
_ETHYL = _e("乙基", "Ethyl", "CC")
_ISOPROPYL = _e("异丙基", "Isopropyl", "CCC", 1)
_TBUTYL = _e("叔丁基", "tert-Butyl", "CC(C)C", 1)
_PHENYL = _e("苯基", "Phenyl", "c1ccccc1")
_HYDROXY = _e("羟基", "Hydroxy", "O")
_METHOXY = _e("甲氧基", "Methoxy", "OC")
_AMINO = _e("氨基", "Amino", "N")
_CARBOXY = _e("羧基", "Carboxy", "C(=O)O")
_NITRO = _e("硝基", "Nitro", "[NH+](=O)[O-]", 0, "[N+](=O)[O-]")
_CYANO = _e("氰基", "Cyano", "C#N")
_CF3 = _e("三氟甲基", "Trifluoromethyl", "C(F)(F)F")

CATEGORIES: tuple[FragmentCategory, ...] = (
    FragmentCategory("common", "常用", (
        _BENZENE, _PYRIDINE, _CYCLOHEXANE, _NAPHTHALENE,
        _METHYL, _ETHYL, _ISOPROPYL, _TBUTYL,
        _HYDROXY, _METHOXY, _AMINO, _CARBOXY,
        _NITRO, _CYANO, _CF3, _PHENYL,
    )),
    FragmentCategory("arene", "芳香烃", (
        _BENZENE,
        _NAPHTHALENE,
        _e("蒽", "Anthracene", "c1ccc2cc3ccccc3cc2c1"),
        _e("菲", "Phenanthrene", "c1ccc2c(c1)ccc1ccccc12"),
        _e("芘", "Pyrene", "c1cc2ccc3cccc4ccc(c1)c2c34"),
        _e("三亚苯", "Triphenylene", "c1ccc2c(c1)c1ccccc1c1ccccc12"),
        _e("联苯", "Biphenyl (4-yl)", "c1ccc(-c2ccccc2)cc1"),
        _e("茚", "Indene", "c1ccc2c(c1)C=CC2"),
        _e("薁", "Azulene", "c1ccc2cccc2cc1"),
    )),
    FragmentCategory("hetero6", "六元杂环", (
        _PYRIDINE,
        _e("嘧啶", "Pyrimidine", "c1cncnc1"),
        _e("吡嗪", "Pyrazine", "c1cnccn1"),
        _e("哒嗪", "Pyridazine", "c1ccnnc1"),
        _e("1,3,5-三嗪", "1,3,5-Triazine", "c1ncncn1"),
        _e("喹啉", "Quinoline", "c1ccc2ncccc2c1"),
        _e("异喹啉", "Isoquinoline", "c1ccc2cnccc2c1"),
        _e("喹喔啉", "Quinoxaline", "c1ccc2nccnc2c1"),
        _e("吖啶", "Acridine", "c1ccc2cc3ccccc3nc2c1"),
    )),
    FragmentCategory("hetero5", "五元杂环", (
        _e("吡咯", "Pyrrole", "c1cc[nH]c1"),
        _e("呋喃", "Furan", "c1ccoc1"),
        _e("噻吩", "Thiophene", "c1ccsc1"),
        _e("咪唑", "Imidazole", "c1cnc[nH]1"),
        _e("吡唑", "Pyrazole", "c1cn[nH]c1"),
        _e("噁唑", "Oxazole", "c1cocn1"),
        _e("异噁唑", "Isoxazole", "c1cnoc1"),
        _e("噻唑", "Thiazole", "c1cscn1"),
        _e("1,2,3-三唑", "1,2,3-Triazole", "c1c[nH]nn1"),
        _e("四唑", "Tetrazole", "c1nnn[nH]1"),
    )),
    FragmentCategory("fused", "稠杂环", (
        _e("吲哚", "Indole", "c1ccc2c(c1)cc[nH]2"),
        _e("苯并咪唑", "Benzimidazole", "c1ccc2[nH]cnc2c1"),
        _e("苯并噻唑", "Benzothiazole", "c1ccc2scnc2c1"),
        _e("苯并呋喃", "Benzofuran", "c1ccc2c(c1)cco2"),
        _e("苯并噻吩", "Benzothiophene", "c1ccc2c(c1)ccs2"),
        _e("咔唑", "Carbazole", "c1ccc2c(c1)[nH]c1ccccc12"),
        _e("二苯并呋喃", "Dibenzofuran", "c1ccc2c(c1)oc1ccccc12"),
        _e("二苯并噻吩", "Dibenzothiophene", "c1ccc2c(c1)sc1ccccc12"),
        _e("嘌呤", "Purine", "c1ncc2[nH]cnc2n1"),
    )),
    FragmentCategory("alicyclic", "脂环", (
        _e("环丙烷", "Cyclopropane", "C1CC1"),
        _e("环丁烷", "Cyclobutane", "C1CCC1"),
        _e("环戊烷", "Cyclopentane", "C1CCCC1"),
        _CYCLOHEXANE,
        _e("环庚烷", "Cycloheptane", "C1CCCCCC1"),
        _e("环辛烷", "Cyclooctane", "C1CCCCCCC1"),
        _e("环戊烯", "Cyclopentene", "C1C=CCC1"),
        _e("环己烯", "Cyclohexene", "C1=CCCCC1"),
        _e("1,3-环戊二烯", "1,3-Cyclopentadiene", "C1=CC=CC1"),
        _e("1,3-环己二烯", "1,3-Cyclohexadiene", "C1=CC=CCC1"),
        _e("1,4-环己二烯", "1,4-Cyclohexadiene", "C1=CCC=CC1"),
    )),
    FragmentCategory("saturated_het", "饱和杂环", (
        _e("环氧乙烷", "Oxirane", "C1CO1"),
        _e("吡咯烷", "Pyrrolidine", "C1CCNC1"),
        _e("四氢呋喃", "Tetrahydrofuran", "C1CCOC1"),
        _e("哌啶", "Piperidine", "C1CCNCC1"),
        _e("哌嗪", "Piperazine", "C1CNCCN1"),
        _e("吗啉", "Morpholine", "C1COCCN1"),
        _e("四氢吡喃", "Tetrahydropyran", "C1CCOCC1"),
        _e("1,4-二氧六环", "1,4-Dioxane", "C1COCCO1"),
    )),
    FragmentCategory("cage", "桥环与笼状", (
        _e("降冰片烷", "Norbornane", "C1CC2CCC1C2"),
        _e("双环[2.2.2]辛烷", "Bicyclo[2.2.2]octane", "C1CC2CCC1CC2"),
        _e("金刚烷", "Adamantane", "C1C2CC3CC1CC(C2)C3"),
        _e("立方烷", "Cubane", "C12C3C4C1C5C2C3C45"),
        _e("三蝶烯", "Triptycene", "C1=CC=C2C(=C1)C3C4=CC=CC=C4C2C5=CC=CC=C35"),
    )),
    FragmentCategory("hydrocarbyl", "烃基", (
        _METHYL,
        _ETHYL,
        _e("正丙基", "n-Propyl", "CCC"),
        _ISOPROPYL,
        _e("正丁基", "n-Butyl", "CCCC"),
        _TBUTYL,
        _e("乙烯基", "Vinyl", "C=C"),
        _e("烯丙基", "Allyl", "C=CC", 2),
        _e("乙炔基", "Ethynyl", "C#C"),
        _PHENYL,
        _e("苄基", "Benzyl", "Cc1ccccc1"),
        _e("苯乙炔基", "Phenylethynyl", "C#Cc1ccccc1"),
    )),
    FragmentCategory("functional", "官能团", (
        _HYDROXY,
        _METHOXY,
        _e("乙氧基", "Ethoxy", "OCC"),
        _e("苯氧基", "Phenoxy", "Oc1ccccc1"),
        _e("巯基", "Sulfanyl", "S"),
        _e("甲硫基", "Methylsulfanyl", "SC"),
        _AMINO,
        _e("甲氨基", "Methylamino", "NC"),
        _e("二甲氨基", "Dimethylamino", "CNC", 1),
        _e("甲酰基", "Formyl", "C=O"),
        _e("乙酰基", "Acetyl", "CC=O", 1),
        _CARBOXY,
        _e("甲氧羰基", "Methoxycarbonyl", "C(=O)OC"),
        _e("氨甲酰基", "Carbamoyl", "C(=O)N"),
        _e("乙酰氨基", "Acetamido", "CC(=O)N", 3),
        _CYANO,
        _e("异氰酸酯基", "Isocyanato", "N=C=O"),
        _NITRO,
        _e("叠氮基", "Azido", "N=[N+]=[N-]"),
        _e("磺酸基", "Sulfo", "O=S(=O)O", 1),
        _e("磷酸基", "Phosphonooxy", "OP(=O)(O)O"),
        _e("三甲基硅基", "Trimethylsilyl", "C[SiH](C)C", 1),
        _CF3,
        _e("氟", "Fluoro", "F"),
        _e("氯", "Chloro", "Cl"),
        _e("溴", "Bromo", "Br"),
        _e("碘", "Iodo", "I"),
    )),
    FragmentCategory("carbonyl_ring", "醌与酰亚胺", (
        _e("对苯醌", "1,4-Benzoquinone", "O=C1C=CC(=O)C=C1", 2),
        _e("1,4-萘醌", "1,4-Naphthoquinone", "O=C1C=CC(=O)c2ccccc21", 2),
        _e("马来酰亚胺", "Maleimide", "O=C1NC(=O)C=C1", 2),
        _e("邻苯二甲酰亚胺", "Phthalimide", "O=C1NC(=O)c2ccccc21", 2),
        _e("芘-4,5,9,10-四酮", "Pyrene-4,5,9,10-tetraone",
           "C1=CC2=C3C(=C1)C(=O)C(=O)C4=CC=CC(=C43)C(=O)C2=O"),
    )),
    FragmentCategory("amino_acid", "氨基酸", (
        _e("甘氨酸", "Glycine", "NCC(=O)O"),
        _e("丙氨酸", "L-Alanine", "N[C@@H](C)C(=O)O"),
        _e("缬氨酸", "L-Valine", "N[C@@H](C(C)C)C(=O)O"),
        _e("亮氨酸", "L-Leucine", "N[C@@H](CC(C)C)C(=O)O"),
        _e("脯氨酸", "L-Proline", "C1C[C@H](NC1)C(=O)O", 3),
        _e("丝氨酸", "L-Serine", "N[C@@H](CO)C(=O)O"),
        _e("半胱氨酸", "L-Cysteine", "N[C@@H](CS)C(=O)O"),
        _e("苯丙氨酸", "L-Phenylalanine", "N[C@@H](Cc1ccccc1)C(=O)O"),
        _e("酪氨酸", "L-Tyrosine", "N[C@@H](Cc1ccc(O)cc1)C(=O)O"),
        _e("色氨酸", "L-Tryptophan", "N[C@@H](Cc1c[nH]c2ccccc12)C(=O)O"),
        _e("组氨酸", "L-Histidine", "N[C@@H](Cc1c[nH]cn1)C(=O)O"),
    )),
    FragmentCategory("nucleobase", "核酸碱基", (
        _e("腺嘌呤", "Adenine", "Nc1ncnc2[nH]cnc12", 6),
        _e("鸟嘌呤", "Guanine", "Nc1nc2[nH]cnc2c(=O)[nH]1", 4),
        _e("胞嘧啶", "Cytosine", "Nc1cc[nH]c(=O)n1", 4),
        _e("胸腺嘧啶", "Thymine", "Cc1c[nH]c(=O)[nH]c1=O", 3),
        _e("尿嘧啶", "Uracil", "O=c1[nH]ccc(=O)[nH]1", 2),
    )),
    FragmentCategory("ligand", "配体与大环", (
        _e("2,2'-联吡啶", "2,2'-Bipyridine", "c1ccc(-c2ccccn2)nc1"),
        _e("环戊二烯基（η⁵）", "Cyclopentadienyl (eta5)", "c1cc[cH-]c1", ("ring", 0)),
        _e("苯（η⁶）", "Benzene (eta6)", "c1ccccc1", ("ring", 0)),
        _e("1,10-菲咯啉", "1,10-Phenanthroline", "c1cnc2c(c1)ccc1cccnc12"),
        _e("乙酰丙酮", "Acetylacetone", "CC(=O)CC(C)=O", 3),
        _e("三苯基膦", "Triphenylphosphine", "P(c1ccccc1)(c1ccccc1)c1ccccc1", 3),
        _e("12-冠-4", "12-Crown-4", "C1COCCOCCOCCO1"),
        _e("15-冠-5", "15-Crown-5", "C1COCCOCCOCCOCCO1"),
        _e("18-冠-6", "18-Crown-6", "C1COCCOCCOCCOCCOCCO1"),
        _e("卟吩", "Porphine", "c1cc2cc3ccc(cc4ccc(cc5ccc(cc1n2)[nH]5)n4)[nH]3"),
    )),
)


def categories() -> tuple[FragmentCategory, ...]:
    return CATEGORIES


def all_entries() -> list[FragmentEntry]:
    """全部唯一条目（按分类顺序，首次出现优先）。"""
    seen: set[str] = set()
    out: list[FragmentEntry] = []
    for cat in CATEGORIES:
        for entry in cat.entries:
            if entry.key not in seen:
                seen.add(entry.key)
                out.append(entry)
    return out


def all_smiles() -> list[str]:
    seen: dict[str, None] = {}
    for entry in all_entries():
        seen.setdefault(entry.smiles, None)
    return list(seen)


def find_entry(key: str) -> FragmentEntry | None:
    for entry in all_entries():
        if entry.key == key:
            return entry
    return None


def find_by_name(name: str) -> FragmentEntry | None:
    name = (name or "").strip()
    for entry in all_entries():
        if entry.name == name:
            return entry
    return None


def matches(entry: FragmentEntry, query: str) -> bool:
    """检索：中文名、英文名（不区分大小写）；SMILES 区分大小写（芳香 / 脂肪原子含义不同）。"""
    raw = (query or "").strip()
    if not raw:
        return True
    q = raw.lower()
    return q in entry.name.lower() or q in entry.en.lower() or raw in entry.smiles
