"""Shared, offline evidence for the chooser and submission gates."""
from collections import Counter

from core.i18n import tr
from .basis_counts import SIZES
from .data import BASIS_ELEMENTS, BASIS_FAMILIES, BASIS_MIN_VERSION, version_supports

_NAMES = {n.casefold(): n for _, names in BASIS_FAMILIES for n in names}
_COVER = {name: frozenset(elements.split(",")) for name, elements in BASIS_ELEMENTS.items()}


def canonical(name):
    return _NAMES.get(name.strip().casefold(), name.strip())


def effective(symbols, entries):
    """Aggregate once, keeping per-atom assignments more specific than element rules."""
    from .mixed_basis import resolve
    res = resolve(entries, symbols)
    elements = {r["element"]: r for r in res.elements}
    groups = Counter()
    for i, raw in enumerate(symbols):
        el = raw.strip().title()
        e, a = elements.get(el, {}), res.atoms.get(i, {})
        groups[el, canonical(a.get("basis") or e.get("basis") or ""), a.get("ecp") or e.get("ecp") or ""] += 1
    return groups


def check(name, el, version):
    if not version_supports(version, BASIS_MIN_VERSION.get(name)):
        return 2, tr("当前版本不支持")
    if name in ("def2-ECP", "dhf-ECP"):
        return 2, tr("仅为赝势")
    if name not in _COVER:
        return 1, tr("待核实")
    if el not in _COVER[name]:
        return 2, tr("不覆盖 {el}", el=el)
    return 0, ""


def issues(primary, groups, version):
    conflicts, unknown = Counter(), False
    for (el, override, ecp), n in groups.items():
        name = override or canonical(primary)
        status, why = check(name, el, version)
        if status == 2:
            conflicts[el, name, why] += n
        elif ecp in _COVER and el not in _COVER[ecp]:
            conflicts[el, ecp, tr("赝势不适用")] += n
        if override and not ecp and SIZES.get(name, {}).get(el, (None, 0))[1]:
            unknown |= not SIZES.get(primary, {}).get(el, (None, 0))[1]
        unknown |= status == 1 or bool(ecp and ecp != "DelECP" and ecp not in _COVER)
    return conflicts, unknown


def explanation(conflicts):
    return "\n".join(tr("⚠ {el} × {n} · {name} · {why}",
                         el=el, n=n, name=name, why=why)
                     for (el, name, why), n in conflicts.items())


def ranked(names, groups, method, version):
    def score(name):
        problems, unknown = issues(name, groups, version)
        if problems:
            return 2, next(iter(problems))[2]
        if unknown:
            return 1, tr("待核实")
        if ("F12" in method.upper()) != name.endswith("-F12"):
            return 1, tr("核对 F12 方法")
        if name.endswith("-DK"):
            return 1, tr("核对相对论设置")
        return 0, ""
    return sorted(((name, *score(name)) for name in names), key=lambda row: row[1])


def auxiliary(cfg):
    if cfg.get("autoaux") or cfg.get("aux_basis") or not cfg.get("aux_auto", True) and not cfg.get("def2j"):
        return cfg.get("aux_basis", "")
    basis = str(cfg.get("basis") or "").lower()
    ri = (cfg.get("ri_approx") or ("RIJCOSX" if cfg.get("def2j") else "")).upper()
    method = str(cfg.get("method", "")).upper()
    if not basis or ri=="NORI":
        return ""
    from .method_catalog import needs_auxc
    if (needs_auxc(cfg.get("method")) and not ri
            and basis in ("def2-svp","def2-tzvp","def2-tzvpp","def2-qzvp","def2-qzvpp")):
        return canonical(basis)+"/C"
    if not ri:
        return ""
    if ri == "RIJK" and basis.startswith("def2-"):
        return "def2/JK"
    if ri in ("RIJCOSX", "RIJONX", "RI-J", "RIJ") or (ri == "RI" and "MP2" not in method):
        if cfg.get("relativistic") or basis.endswith("-dk"):
            return "SARC/J"
        if basis.startswith("def2-") or cfg.get("def2j"):
            return "def2/J"
    if "MP2" in method and ri == "RI" and basis in ("def2-svp", "def2-tzvp", "def2-tzvpp", "def2-qzvp"):
        return canonical(basis) + "/C"
    return ""


def size_info(primary, groups):
    """Count contracted and fully uncontracted spherical functions per atom."""
    contracted = primitives = 0
    for (el, override, _), n in groups.items():
        info = SIZES.get(override or canonical(primary), {}).get(el)
        if not info:
            return None, None
        contracted += info[0] * n
        primitives += info[2] * n
    return contracted, primitives


def input_issues(text, version=None):
    """Conservative checks for edited previews and queued files, never infer missing geometry."""
    import re
    from .data import method_is_composite
    from .memory import parse_inp_to_jobs

    from .method_catalog import issue
    previous = []
    if re.search(r"(?im)^\s*# ORCAVIEW-DRAFT PM6",text):
        return 1,issue("PM6",version)
    from core.orca_syntax import uncomment
    text = uncomment(text)
    sections = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*\n?", text)
    for step, section in enumerate(sections, 1):
        if not section.strip():
            continue
        try:
            parsed = parse_inp_to_jobs(section)
        except (IndexError, ValueError, TypeError):
            parsed = []
        if parsed:
            cfg=parsed[0]
            reason=issue(cfg.get("method",""),version,cfg)
            if reason:
                return step,reason
        geom = re.search(r"(?ims)^\s*\*\s*(?:xyz|int)\s+[-+]?\d+\s+\d+[^\n]*\n(.*?)^\s*\*", section)
        if geom:
            previous = [line.strip() for line in geom[1].splitlines() if line.strip()]
        elif re.search(r"(?im)^\s*(?:\*|%coords)", section):
            previous = []
        if not previous:
            continue
        route = " ".join(re.findall(r"(?im)^\s*!(.*)", section))
        basis = [canonical(b) for b in route.split() if b.casefold() in _NAMES]
        if len(basis) != 1:
            continue
        # External definitions and alternate coordinate forms may not be fully resolvable.
        if re.search(r"(?i)\b(?:AddGTO|GTOName|GTOAux|GTO)\b", section):
            continue
        if not parsed:
            continue
        if method_is_composite(cfg.get("method", "")):
            continue
        entries, symbols = [], []
        for el, value in re.findall(r'(?i)\bNewGTO\s+([a-z]{1,2})\s+"([^"]+)"', section):
            entries.append({"element": el.title(), "basis": value})
        valid = True
        for i, row in enumerate(previous):
            atom = re.match(r"([a-zA-Z]{1,2})(?:\(\d+\))?\s+[-+.\d]", row)
            if not atom:
                valid = False
                break
            symbols.append(atom[1])
            if inline := re.search(r'(?i)\bNewGTO\s+"([^"]+)"', row):
                entries.append({"atom_index": i, "basis": inline[1]})
        if not valid or len(entries) != len(re.findall(r"(?i)\bNewGTO\b", section)):
            continue
        from .data import F12_AUX, F12_AUX_ELEMENTS
        for name,orbital in F12_AUX.items():
            if name.casefold() not in route.casefold().split():
                continue
            if basis[0].casefold()!=orbital.casefold() and not entries:
                return step,tr("{aux} 需要与 {basis} 配套。",aux=name,basis=orbital)
            missing=sorted(set(symbols)-set(F12_AUX_ELEMENTS[name].split(",")))
            if missing and not entries:
                return step,tr("{basis} 不支持 {elements}。",basis=name,elements=", ".join(missing))
        errors, _ = issues(basis[0], effective(symbols, entries), version or "7.0")
        if errors:
            return step, explanation(errors)
    return None
