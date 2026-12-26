"""Local checks for the editable ORCA preview. Do not run a calculation to validate a form."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import get_close_matches
from functools import lru_cache
import re

from core.i18n import tr
from . import data


@dataclass(frozen=True)
class Hint:
    """Render cached diagnostics in the selected language without rescanning the input."""
    zh: str
    en: str

    @classmethod
    def tr(cls, text, **values):
        return cls(tr(text, _lang="zh_CN", **values), tr(text, _lang="en_US", **values))

    def __str__(self):
        from core.i18n import get_language
        return self.en if get_language() == "en_US" else self.zh

    def __add__(self, other):
        return Hint(self.zh + other.zh, self.en + other.en)


@dataclass(frozen=True)
class Diagnostic:
    line: int  # 1-based
    column: int  # Python code points, zero-based
    token: str
    reason: str | Hint
    warning: bool = False
    required: str = ""

    @property
    def message(self):
        if self.warning:
            return tr("第 {n} 行 · {detail}", n=self.line, detail=self.reason)
        return tr("第 {n} 行 · {token}：{reason}", n=self.line, token=self.token, reason=self.reason)


# Blocks and scalar directives have different termination rules (ORCA manual, input §2.1).
_BLOCKS = set(
    """
autoci basis casresp casscf chelpg cim cis tddft compound conical coords cosmors cpcm
docker eda elprop eprnmr esd frag freq geom goat ice iceci cipsi irc lft loc mcrpa md
mdci mecp method mm mp2 mrcc mrci mtr nbo ndoparas neb numgrad output pal paras plots
qmmm rel rocis rr scf shark solvator symmetry sym vpt2 xtb tddftgrad tddftresponse
orca_mdci solvation cosmo pointcharge polar pol scfgrad uco cpscf scfresponse
""".split()
)
_SCALARS = set("base cclib id ljcoefficients maxcore moinp pointcharges".split())
_ROUTE = """
SCNL CalcGuessEnergy HF KS DFT BP B3LYP/G B3LYP-G B3LYP5 B3LYP D3 D3BJ D3ZERO D4 D4ATM D4(EEQ)
D2 D3ABC D3TB D3BJATM D3TZ NoD3 NoD4 DSD-BLYP PWPB95 PBEh-3c B97-3c r2SCAN-3c
RIJ RIJCOSX RI-JK RI-J RIJK RI-DFT COSX NOCOSX RIJCOSX NoRIJCOSX NORI NOCOSX
RI-MP2 RIJCOSX NoTrah NoSlowConv NoIter NoFinalGrid DKH DKH2 DKH3 DKH4 ZORA
SARC/J SARC2-QZVP/J def2-TZVP/C def2-SVP/C def2-QZVP/C def2-QZVPP/C CPCM SMD ALPB
NormalSCF LooseSCF SloppySCF StrongSCF TightSCF VeryTightSCF ExtremeSCF
NormalOpt LooseOpt TightOpt VeryTightOpt ExtremeOpt VeryLooseOpt NOSYM NoSymm
UseSym Symmetry NoAutoStart AutoStart MORead MOInp GuessMode HCore PAtom PModel
NMR EPR Raman AnFreq NumFreq NumGrad NumHess AnGrad EnGrad TightPNO NormalPNO
LoosePNO VeryTightPNO TightPNO+ GridX FinalGrid NoFinalGrid NoGrid NoPOP NoMulliken
CIS TDA TDDFT TD-DFT NEB NEB-CI NEB-TS CINEB Fast-NEB-TS Zoom-NEB-TS OptTS
OptH OptC Opt Freq SP GOAT SCF Hess Energy XYZFile PDBFile PrintBasis PrintMOs
NBO NPA NBOFILE AIM AIMALL Molden KeepDens KeepTransDensity MORead UCO UNO
AutoAux AuxJ AuxJK AuxC NormalPrint SmallPrint MiniPrint LargePrint NoPrint PrintGap
SlowConv VerySlowConv SOSCF KDIIS DIIS AllPop Hirshfeld Loewdin Mulliken CHELPG
Mayer MayerPop MBIS RESP DRACO CHELPG(LARGE) RIJONX Mass2016 NOCHEMCORE FrozenCore
NoFrozenCore F12 CABS AutoCABS ESD(ABS) ESD(FLUOR) ESD(PHOSP) TightPNO
ROCIS NEVPT2 CASSCF DLPNO-CCSD(T) DLPNO-CCSD(T1) SOS-MP2 SCS-MP2
XTB1 XTB2 GFN1-xTB GFN2-xTB GFN-FF MD COPT CASSCF NOCOSX XTBFF
QM/MM QMMM QM/XTB QM/QM2 QM/QM2/MM Zoom-NEB NEB-IDPP IRC Compound SARC/J
""".split()
_PARAMETERIZED = {
    "cpcm",
    "smd",
    "alpb",
    "cosmo",
    "cosmors",
    "ddcosmo",
    "libxc",
    "esd",
    "xtb2",
    "xtb1",
    "solvator",
    "chelpg",
    "smear",
    "smeartemp",
}


_SUBBLOCKS = {
    "basis": "newgto newecp newauxgto newauxjgto newauxjkgto newauxcgto newcabs addgto addauxgto",
    "geom": "constraints scan modify_internal addextrabonds hybrid_hess ts_mode ts_active_atoms",
    "freq": "partial_hess",
    "coords": "coords",
    "scf": "rotate",
}
_SUBBLOCKS = {name: set(keys.split()) for name, keys in _SUBBLOCKS.items()}
_INTEGER = {
    "scf": {"maxiter": 1, "diismaxeq": 1},
    "geom": {"maxiter": 1, "recalc_hess": 1},
    "tddft": {"nroots": 1, "iroot": 0, "maxdim": 1, "maxiter": 1},
    "cis": {"nroots": 1, "iroot": 0, "maxdim": 1, "maxiter": 1},
}
_FIELDS = {
    "scf": "maxiter conv convergence tole tolerr tolmaxp tolrMSP tolg tolx guess damping "
    "dampfac dampmax dampmin damperr diis diismaxeq diisstart soscf soscfstart "
    "shift shifterr direct resetfreq brokensym flipspin finalms stabperform efield "
    "efieldorigin qfield smeartemp trah autotraH levelshift",
    "geom": "maxiter maxstep trust tole tolrmsg tolmaxg tolmaxd tolrmsd coordsys "
    "calc_hess recalc_hess inhess inhessname step updater",
    "tddft": "nroots iroot triplets singlets irootmult maxdim maxiter tda donto dosoc "
    "doscs dotdm doquad tole tolr",
    "freq": "temp pressure scale quasirrho cutofffreq centraldiff increment",
    "cpcm": "smd smdsolvent epsilon refrac surfacetype radii draco",
}
_FIELDS = {b: set(names.lower().split()) for b, names in _FIELDS.items()}
# Names in the editor plus common options accepted in hand-written input.
# Preserve complete, specialist nested sections and free-form method modules.
_FIELDS["scf"].update(
    """
convergence convforced directreset directresetfreq directresetthresh resetfreq
convergencecriteria convcheckmode convcheckpop convcheckmaxp convcheckrmsp convcheckgrad
convcheckdensity tolenergy erronmaxit nofinalgrid finalgrid usecheapints guessmode
guessfile guessmode hftyp dfttyp uhf rohf_case lockalpha lockbeta lshift
damp dampingcntrl dampingfactor shiftcntrl levelshift shiftup shiftdn shiftfac
ignoreconv diismaxit soscfmaxit diismode diismaxeq diismaxmem diisstart diiserror diisbfrac diissosextrapolate
dampErr dampingcntrl diisfac diismaxratio diisflush diisstd trahstart trahmaxit
trahtrust trahconv trahprecond autoTrahIter autoTrahNInter autoTrahTol
soscfstart sosCFTol maxdim mindiag maxdisk maxcore endftol brokensym bs brokenSymmetry
frach smear smearTemp fracocc fracoccTol smearing spinflip flipspin finalms
rotate uno uco doscf stabilityanalysis stabrestartuhfifunstable stabdtol stabmaxdim
stabnroots stabtriplet stabsinglet stabperform stabguessvectors stabmaxiter stageless
efield efieldorigin efieldoriginchoice qfield efieldcenter qfieldorigin
thresh tcut tcutmo tcutpre tcfit tolints tolpre tdamps tolortho tolserr tolErr
maxconv useSym usesymmetry printlevel print printguess printbasis printmos
occupations occnum alphaocc betaocc keepdens usebroken useguess readinitialguess
s2guess safetymargin gsorb initialms singletcoupling constrainedscf cscf
mom momtype momstart deltascf pmom dososcf smartscf smartscfmode
""".lower().split()
)
_FIELDS["geom"].update(
    """
tolmaxg tolrmsg tolmaxd tolrmsd optlevel conv convergence constraintconstraints
calchess numhess calc_hess recalc_hess hybrid_hess hybrid_hess_file hybrid_hess_mode
inhess inhessname update coordsys usesym cartfallback cartesian
maxstep trust maxiter trustmin minstep mintrust maxtrust
freezehydrogens optimizehydrogens projecttr projecttrout hess2el
scanconstraints scanscheme scanrelax scanmodes scants_method scantsmode
ts_mode ts_active_atoms ts_active_atoms_only tsmode optimizer gdiis
gdiismaxeq gdiisstart gdiismaxstep bmatrix printlevel print
""".split()
)
_FIELDS["tddft"].update(
    """
mode ethresh tda triplets singlets triplet dorpa cis nroots iroot irootmult
maxdim maxiter tolR tolE tprint tcut otrim estore window orbwin ewin
followiroot keepdens nrootsvec ntostates ntothresh ntoStates ntostate
doquad dofullsemiclassical dohighermoments dorisi dorisoc dosoc dosocgrad
doNACME nacme states doTDM doNTO doTDA doDynamical doSaveUnrelaxedDensity
origin gauge ispin useQDef useQPEq cpcmeq cpcmneq cpcmMode cpcmstate specificstate
printlevel print sf stda stddft donto dontograd dondo natorbs
""".lower().split()
)
_FIELDS["cis"] = _FIELDS["tddft"]
_FIELDS["freq"].update(
    """
cutofffreq scale quasirrho temp pressure centraldiff increment printlevel
projecttr projecttrout thermochem restart readhess hessname ramannum raman
dohess docpscf doir dodipole dodraman dothermo anharmonic vibfscale
""".split()
)
_FIELDS["cpcm"].update(
    """
smdsolvent surfacetype surfacetype_gaussian radii radiustype rsolv rmin rmax
scale radiusscale fepstype epsilon refrac solvent smd smd18 smdsolvent draco
smdsolventname numleb maxiter printlevel thresh gridsize smooth switch solventname
""".split()
)


def _check_block_line(block, line, offset, depth, problem):
    """Count nested terminators and check common controls without consuming custom fields."""
    masked = re.sub(r'"[^"]*"', lambda m: " " * len(m[0]), line[offset:])
    tokens = list(re.finditer(r"[^\s=]+", masked))
    if not tokens:
        return depth
    key = tokens[0][0].casefold()
    if depth == 1 and key != "end":
        loc = offset + tokens[0].start()
        if key in _INTEGER.get(block, {}):
            minimum = _INTEGER[block][key]
            param = tokens[1] if len(tokens) > 1 and tokens[1][0].casefold() != "end" else None
            if param is None:
                problem(tokens[0][0], Hint.tr("缺少参数。"), loc)
            elif not re.fullmatch(r"\+?[0-9]{1,10}", param[0]) or int(param[0]) < minimum:
                problem(
                    param[0], Hint.tr("应填写不小于 {value} 的整数。", value=minimum), offset + param.start()
                )
        elif (
            block in _FIELDS
            and key not in _FIELDS[block]
            and key not in _SUBBLOCKS.get(block, ())
            and re.fullmatch("[a-z_][a-z_0-9]{1,80}", key)
        ):
            near = get_close_matches(key, _FIELDS[block], n=1, cutoff=0.87)
            explanation = Hint.tr("未识别 %{block} 中的参数。", block=block)
            if near:
                explanation += Hint.tr(" 请检查是否为 {name}。", name=near[0])
            problem(tokens[0][0], explanation, loc)
    for t in tokens:
        word = t[0].casefold()
        if not depth:
            problem(word, Hint.tr("end 后有多余内容。"), offset + t.start())
            break
        if word == "end":
            depth -= 1
        elif depth == 1 and word in _SUBBLOCKS.get(block, ()):
            depth += 1
    return depth


@lru_cache(maxsize=1)
def _catalog():
    from .method_catalog import ALIASES
    from .orca_keywords_help import ORCA_KEYWORDS

    words = list(_ROUTE) + list(ALIASES) + list(data.AUX_BASES) + list(data.GRID_LEVELS)
    words.extend(e.keyword for e in ORCA_KEYWORDS if e.placement == "bang")
    words.extend(name for name, _ in data.METHODS)
    words.extend(name for _, bases in data.BASIS_FAMILIES for name in bases)
    words.extend(data.BASIS_ELEMENTS)
    for options in (
        data.SYMMETRY,
        data.DISPERSION_OPTIONS,
        data.REFERENCE_TYPES,
        data.RI_OPTIONS,
        data.RELATIVISTIC_OPTIONS,
        data.PNO_LEVELS,
        data.SCF_STRATEGIES,
        data.SCF_GUESSES,
        data.PRINT_LEVELS,
    ):
        words.extend(name for _, name in options)
    words.extend(
        name for name, _ in data.QUICK_EXTRA_KEYWORDS if name not in ("EField", "QField", "SmearTemp")
    )
    minimum = {}
    for table in (
        data.METHOD_MIN_VERSION,
        data.BASIS_MIN_VERSION,
        data.SCF_STRATEGY_MIN_VERSION,
        data.RELATIVISTIC_MIN_VERSION,
    ):
        minimum.update((k.casefold(), v) for k, v in table.items())
    for alias, name in ALIASES.items():
        if name.casefold() in minimum:
            minimum[alias.casefold()] = minimum[name.casefold()]
    for _, route, task in data.TASKS:
        words.extend(route.split())
        if task in data.TASK_MIN_VERSION:
            minimum[route.casefold()] = data.TASK_MIN_VERSION[task]
    return {s.casefold(): s for s in words if s}, minimum


def _route_tokens(text, offset):
    """Keep basis functions and solvent names containing brackets/commas together."""
    depth = 0
    start = None
    for i in range(offset, len(text)):
        if not depth and (text[i].isspace() or text[i] in ",!"):
            if start is not None:
                yield start, text[start:i]
                start = None
            continue
        if start is None:
            start = i
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth = max(0, depth - 1)
    if start is not None:
        yield start, text[start:]


def _route_check(token, version):
    key = token.casefold()
    known, minimum = _catalog()
    required = minimum.get(key)
    if required and not data.version_supports(version, required):
        return data.version_message(token, version, required), required
    if key in known or key in minimum:
        return "", ""
    if re.fullmatch(r"(?:pal[1-9]\d*|(?:def|final)?gridx?[1-9]|(?:very)?tightscf)", key):
        return "", ""
    if (
        key.split("(")[0] in _PARAMETERIZED
        and re.fullmatch(r"[^()]+\(.+\)", key)
        and key.count("(") == key.count(")")
    ):
        return "", ""
    if re.fullmatch(
        r"(?:[36]-\d{2,3}\+{0,2}g(?:\*{0,2}|\([a-z\d,]+\))|"
        r"(?:aug-|d-aug-|jun-|jul-)?cc-p(?:w?c)?v[dtq56]z(?:-pp|-dk|-f12)?(?:/c|/jk)?|"
        r"(?:(?:dkh|zora|ma|x2c)-)*def2-(?:svp|[tq]zv)p?d?(?:/c|/jk|/j)?)",
        key,
    ):
        return "", ""
    suggestion = get_close_matches(key, known, n=1, cutoff=0.75) if len(key) <= 64 else []
    msg = Hint.tr("未识别的 ORCA 关键词。")
    if suggestion:
        msg += Hint.tr(" 请检查是否为 {name}。", name=known[suggestion[0]])
    return msg, ""


def diagnose(raw, version, *, symbols=()):
    """Return position-aware errors and non-blocking version warnings, per job.

    Only claim errors we can check locally. Specialist nested block grammars belong
    to ORCA. For these blocks check the outer envelope, preserving custom contents.
    """
    issues = []
    if not raw.strip():
        return [Diagnostic(1, 0, "!", Hint.tr("请输入计算关键词或输入块。"))]
    block = ""
    seen = set()
    pal = {}
    geometry = False
    compound = in_step = False
    start = None
    depth = 0
    for number, original in enumerate(raw.splitlines(), 1):
        # ORCA comments may be delimited by two # on the same line.
        def mask(match):
            token = match[0]
            if token.startswith("#"):
                return " " * len(token)
            return token

        line = re.sub(r'"[^"]*"|#[^#]*(?:#|$)', mask, original).rstrip()
        value = line.lstrip()
        if not value:
            continue
        pos = len(line) - len(value)

        def problem(token, reason, col=pos, required="", number=number):
            issues.append(Diagnostic(number, col, token, reason, bool(required), required))

        def unclosed(start=start):
            if start:
                issues.append(Diagnostic(*start, Hint.tr("输入块缺少 end。")))

        if compound:
            if re.fullmatch(r"(?i)newstep\s*;?", value):
                in_step = True
                seen.clear()
                pal.clear()
                continue
            if re.fullmatch(r"(?i)stepend\s*;?", value):
                if block:
                    unclosed()
                    block = ""
                in_step = False
                continue
            if not in_step:
                if re.fullmatch(r"(?i)end\s*;?", value):
                    compound = False
                # Preserve script text, do not interpret or execute it.
                continue
        if geometry:
            if value.startswith("*"):
                geometry = False
                continue
            if not value.startswith(("!", "%", "$")):
                continue
            problem(value.split()[0], Hint.tr("前面的坐标段缺少结束符 *。"))
            geometry = False
        if (
            value.startswith(("!", "%", "$", "*"))
            and block
            and not (value.startswith("*") and block in ("basis", "coords", "plots"))
        ):
            unclosed()
            block = ""
        if re.match(r"(?i)^\$new_job\b", value):
            seen.clear()
            pal.clear()
            continue
        if value.startswith("!"):
            if not value.strip("! "):
                problem("!", Hint.tr("请输入计算关键词或输入块。"))
            for column, token in _route_tokens(line, pos + 1):
                msg, required = _route_check(token, version)
                if msg:
                    problem(token, msg, column, required)
            continue
        if value.startswith("*") and not block:
            header = re.match(
                r"(?i)^\*\s*(xyzfile|xyz|int|gzmt|intfile|gzmtfile)\s+([+-]?\d+)\s+(\d+)\b", value
            )
            if not header or len(header[3]) > 7 or int(header[3]) < 1:
                problem(value, Hint.tr("请检查坐标类型、电荷与自旋多重度。"))
            geometry = not re.match(r"(?i)^\*\s*(xyzfile|intfile|gzmtfile)\b", value)
            start = (number, pos, "*")
            continue
        if value.startswith("%"):
            marker = re.match(r"%[ \t]*[A-Za-z_0-9]+", value)
            head = marker[0] if marker else value.split()[0]
            block = head[1:].strip().casefold()
            start = (number, pos, head)
            depth = 1
            if block not in _BLOCKS and block not in _SCALARS:
                problem(head, Hint.tr("未识别的 ORCA 输入指令。"))
                block = ""
                continue
            if block in ("pal", "maxcore"):
                if block in seen:
                    problem(head, Hint.tr("同一作业中重复设置了 {name}。", name=head))
                seen.add(block)
            pos += len(head)
            if block in _SCALARS:
                field = line[pos:].strip()
                if block == "maxcore" and (
                    not re.fullmatch(r"[0-9]{1,7}", field) or not 128 <= int(field) <= 1_000_000
                ):
                    problem(
                        field or head,
                        Hint.tr("每核内存应为 128 至 1000000 MB 的整数。"),
                        line.index(field, pos) if field else start[1],
                    )
                elif not field:
                    problem(head, Hint.tr("缺少参数。"), start[1])
                block = ""
                continue
            if block == "compound":
                compound = not line[pos:].strip()
                block = ""
                continue
        if not block:
            problem(value.split()[0], Hint.tr("此行应以 !、%、* 或 $new_job 开头。"))
            continue
        if block == "pal":
            fields = list(re.finditer(r"[^\s=]+", line[pos:]))
            i = 0
            while i < len(fields):
                name = fields[i][0]
                key = name.casefold()
                at = pos + fields[i].start()
                if key == "end":
                    if i + 1 < len(fields):
                        problem(fields[i + 1][0], Hint.tr("end 后有多余内容。"), pos + fields[i + 1].start())
                    block = ""
                    break
                i += 1
                if key not in ("nprocs", "nprocs_world", "nprocs_group"):
                    problem(
                        name, Hint.tr("%pal 中的参数无效。请使用 nprocs、nprocs_world 或 nprocs_group。"), at
                    )
                    if i < len(fields) and fields[i][0].lstrip("+-").isdigit():
                        i += 1
                    continue
                k = "group" if key == "nprocs_group" else "total"
                if k in pal:
                    problem(name, Hint.tr("同一作业中重复设置了 {name}。", name=name), at)
                if i == len(fields) or fields[i][0].casefold() == "end":
                    problem(name, Hint.tr("缺少参数。"), at)
                    continue
                count = fields[i][0]
                if not re.fullmatch(r"\d{1,4}", count) or not 1 <= int(count) <= 1024:
                    problem(count, Hint.tr("核数应为 1 至 1024 的整数。"), pos + fields[i].start())
                else:
                    pal[k] = int(count)
                    if pal.get("group", 1) > pal.get("total", 1024):
                        problem(count, Hint.tr("每组核数不能超过总核数。"), pos + fields[i].start())
                i += 1
            continue
        if block == "eprnmr":
            content = line[pos:]
            cutoff = re.search(r"(?i)\bSpinSpinRThresh\b\s*=?\s*(\S*)", content)
            if cutoff:
                import math
                try:
                    distance = float(cutoff[1].rstrip(";"))
                    if not math.isfinite(distance) or distance <= 0:
                        raise ValueError
                except ValueError:
                    problem(cutoff[0], Hint.tr("距离上限须为正数。"), pos+cutoff.start())
            pairs = re.search(r"(?i)\bSpinSpinAtomPairs\b\s*=?\s*(.*)", content)
            if pairs:
                entries = pairs[1].split(";", 1)[0].strip()
                entries = re.sub(r"(?i)\bend\s*$", "", entries)
                pair = re.compile(r"\{\s*(\d{1,7}|\*)\s+(\d{1,7}|\*)\s*\}")
                if entries and pair.sub("", entries).strip():
                    problem(pairs[0], Hint.tr("请检查 SpinSpinAtomPairs 的核对格式。"), pos+pairs.start())
                for match in pair.finditer(entries):
                    values = [int(k) for k in match.groups() if k != "*"]
                    if (len(values) == 2 and values[0] == values[1]) or (
                            symbols and not re.search(r"(?im)^\s*\*\s*(?:int|xyz|gzmt)", raw)
                            and any(value >= len(symbols) for value in values)):
                        problem(match[0], Hint.tr("核对中的原子编号不正确，ORCA 从 0 开始编号。"),
                                pos+pairs.start(1)+match.start())
        depth = _check_block_line(block, line, pos, depth, problem)
        if not depth:
            block = ""
    if block and start:
        issues.append(Diagnostic(*start, Hint.tr("输入块缺少 end。")))
    if compound:
        issues.append(Diagnostic(number, 0, original.strip() or "%compound", Hint.tr("输入块缺少 end。")))
    if geometry and start:
        issues.append(Diagnostic(*start, Hint.tr("坐标段缺少结束符 *。")))
    # Cartesian rows must be complete. Leave internal coordinates and nested
    # basis blocks to their own grammars, and preserve the supplied input.
    from core.orca_coordinates import HEADER, InvalidCoordinate, inline

    for header in HEADER.finditer(raw):
        if header[1].casefold() != "xyz":
            continue
        try:
            inline(raw, header)
        except InvalidCoordinate as exc:
            bad = raw.splitlines()[exc.line - 1]
            issues.append(
                Diagnostic(
                    exc.line, max(0, bad.find(exc.token)), exc.token, Hint.tr("请检查元素符号和三个坐标值。")
                )
            )
        except ValueError:
            pass  # missing terminator already reported by the outer scanner
    return issues


def version_marks(raw, version):
    """Reposition version labels when changing ORCA targets, without revalidating blocks."""
    issues = []
    _, minimum = _catalog()
    for number, line in enumerate(raw.splitlines(), 1):
        if not line.lstrip().startswith("!"):
            continue
        for column, token in _route_tokens(line.split("#", 1)[0], line.index("!") + 1):
            required = minimum.get(token.casefold())
            if required and not data.version_supports(version, required):
                reason = data.version_message(token, version, required)
                issues.append(Diagnostic(number, column, token, reason, True, required))
    return issues
