"""Method metadata separate from the spelling used by ORCA's input parser."""
from functools import lru_cache
import unicodedata

from core.i18n import tr
from .data import METHODS, METHOD_MIN_VERSION, version_supports

NAMES = tuple(m for m, _ in METHODS)
POPULAR = "B3LYP PBE0 R2SCAN-3C WB97X-D4 M062X BP86 HF RI-MP2 DLPNO-CCSD(T) GFN2-xTB".split()
CATEGORIES = ("DFT","HF","post","multi","composite","semi","ff")
EXCITED = {"ROCIS","ROCIS/DFT","EOM-CCSD","STEOM-CCSD","DLPNO-STEOM-CCSD"}
ACTIVE = {"CASSCF","NEVPT2","FIC-NEVPT2","DLPNO-NEVPT2","CASPT2","CASPT2-K"}
D3 = {"DSD-BLYP","DSD-PBEP86"}
LIBXC = frozenset("""PWLDA VWN5 BLYP GLYP MPWLYP MPWPW OLYP RPW86PBE PW91 PBE RPBE REVPBE XLYP
B97M-V B97M-D3BJ B97M-D4 M06L R2SCAN RSCAN SCANFUNC TPSS BHANDHLYP B1LYP B3PW91 B3LYP
B3LYP/G CAM-B3LYP LC-BLYP MPW1LYP MPW1PW PBE0 PW1PW REVPBE0 REVPBE38 WB97 WB97X WB97X-D3
WB97X-V WB97X-D3BJ WB97X-D4 M06 M062X PW6B95 R2SCANH R2SCAN0 R2SCAN50 TPSS0 TPSSH WB97M-V
WB97M-D3BJ WB97M-D4""".split())
DRAFT = set("CC2 CC3 CCSDT MP4 CISDT CPF RASSCF ORMAS DMRG MRCI DDCI3 MR-EOM-CC FCI QD-NEVPT2".split())


def labels(language=None):
    return {
        "DFT":"DFT", "HF":"HF", "post":tr("后 HF", _lang=language), "multi":tr("多参考", _lang=language),
        "composite":tr("复合", _lang=language), "semi":tr("半经验", _lang=language), "ff":tr("力场", _lang=language),
        "hyb":tr("杂化 GGA", _lang=language), "mhyb":tr("杂化 meta-GGA", _lang=language), "range":tr("范围分离杂化", _lang=language),
        "double":tr("全局双杂化", _lang=language), "rdouble":tr("范围分离双杂化", _lang=language), "pert":tr("微扰", _lang=language),
        "cluster":tr("耦合簇", _lang=language), "ci":tr("组态相互作用", _lang=language), "pair":tr("电子对方法", _lang=language),
        "cas":tr("活性空间", _lang=language), "comp":tr("复合方法", _lang=language), "semiemp":tr("半经验轨道模型", _lang=language),
        "tb":tr("扩展紧束缚", _lang=language), "mm":tr("分子力学", _lang=language), "exc":tr("激发态", _lang=language),
        "Minnesota":tr("明尼苏达", _lang=language), "RPA":tr("无规相近似", _lang=language),
    }


TYPES, GROUPS, FAMILIES = {}, {}, {}


def _types(group, **kw):
    for key, methods in kw.items():
        for m in methods.split():
            GROUPS[m] = group
            TYPES[m] = key


_types("DFT", LDA="HFS LDA LSD VWN VWN3 VWN5 PWLDA PZ81",
       GGA="BP86 BLYP OLYP GLYP XLYP PW91 MPWPW MPWLYP PBE RPBE REVPBE RPW86PBE PWP",
       **{"meta-GGA":"B97M-V B97M-D3BJ B97M-D4 SCANFUNC RSCAN R2SCAN M06L TPSS REVTPSS Skala"},
       hyb="B1LYP B3LYP B3LYP/G O3LYP X3LYP B1P86 B3P86 B3PW91 PW1PW MPW1PW MPW1LYP PBE0 REVPBE0 REVPBE38 BHANDHLYP B97",
       mhyb="M06 M062X PW6B95 TPSSH TPSS0 R2SCANH R2SCAN0 R2SCAN50",
       range="WB97 WB97X WB97X-V WB97X-D3 WB97X-D3BJ WB97X-D4 WB97X-D4REV CAM-B3LYP LC-BLYP LC-PBE WB97M-V WB97M-D3BJ WB97M-D4 WB97M-D4REV WR2SCAN COACH",
       double="""DSD-PBEB95 DSD-BLYP DSD-PBEP86 DSD-BLYP/2013 DSD-PBEP86/2013
       REVDSD-PBEP86/2021 REVDSD-PBEP86-D4/2021 REVDOD-PBEP86/2021 REVDOD-PBEP86-D4/2021
       B2PLYP mPW2PLYP B2GP-PLYP B2K-PLYP B2T-PLYP B2NC-PLYP PWPB95 PBE-QIDH PBE0-DH R2SCAN-CIDH
       R2SCAN-QIDH R2SCAN0-2 R2SCAN0-DH PR2SCAN50 PR2SCAN69 KPR2SCAN50 SCS-PBE-QIDH SOS-PBE-QIDH
       SCS-B2GP-PLYP21 SOS-B2GP-PLYP21 SCS-B2PLYP21 SOS-B2PLYP21""",
       rdouble="""WB97X-2 WPR2SCAN50 RSX-QIDH RSX-0DH WB2PLYP WB2GP-PLYP WB88PP86 WPBEPP86
       SCS-WB2GP-PLYP SOS-WB2GP-PLYP SCS-RSX-QIDH SOS-RSX-QIDH SCS-WB88PP86 SOS-WB88PP86
       SCS-WPBEPP86 SOS-WPBEPP86 WB97M(2)""")
_types("HF", **{"Hartree–Fock":"HF"})
_types("post", pert="MP2 F12-MP2 RI-MP2 RIJKMP2 SCS-MP2 DLPNO-MP2 MP3 MP4",
       cluster="CC2 CC3 CCSD CCSDT CCSD(T) DLPNO-CCSD DLPNO-CCSD(T) DLPNO-CCSD(T1)",
       ci="CISD CISDT QCISD FCI", pair="CEPA/1 CPF", RPA="RI-RPA", exc=" ".join(sorted(EXCITED)))
_types("multi", cas="CASSCF RASSCF ORMAS DMRG", ci="MRCI DDCI3", cluster="MR-EOM-CC",
       pert="NEVPT2 FIC-NEVPT2 DLPNO-NEVPT2 QD-NEVPT2 CASPT2 CASPT2-K")
_types("composite", comp="HF-3c B97-3C R2SCAN-3C PBEH-3C B3LYP-3C WB97X-3C")
_types("semi", semiemp="MNDO AM1 PM3 PM6 MNDOD ZINDO/1 ZINDO/2 ZINDO/S ZNDDO/1 ZNDDO/2",
       tb="GFN0-xTB GFN1-xTB GFN2-xTB g-xTB")
_types("ff", mm="GFN-FF SURFF")


def _family(key, names):
    FAMILIES[key] = frozenset(names.split())


_family("VWN", "VWN VWN3 VWN5")
_family("PW91", "PW91 B3PW91 PW1PW")
_family("mPW", "MPWPW MPWLYP MPW1LYP MPW1PW mPW2PLYP")
_family("BLYP", "BLYP B1LYP B3LYP B3LYP/G CAM-B3LYP B3LYP-3C LC-BLYP BHANDHLYP")
_family("B3LYP", "B3LYP B3LYP/G CAM-B3LYP B3LYP-3C")
_family("PBE", "PBE PBE0 RPBE REVPBE REVPBE0 REVPBE38 LC-PBE PBEH-3C PBE-QIDH PBE0-DH")
_family("TPSS", "TPSS TPSSH TPSS0 REVTPSS")
_family("SCAN", "SCANFUNC RSCAN R2SCAN R2SCANH R2SCAN0 R2SCAN50 R2SCAN-3C WR2SCAN R2SCAN-CIDH R2SCAN-QIDH R2SCAN0-2 R2SCAN0-DH PR2SCAN50 PR2SCAN69 KPR2SCAN50 WPR2SCAN50")
_family("Minnesota", "M06 M06L M062X")
_family("B97", "B97 B97M-V B97M-D3BJ B97M-D4 B97-3C")
_family("ωB97", "WB97 WB97X WB97X-V WB97X-D3 WB97X-D3BJ WB97X-D4 WB97X-D4REV WB97M-V WB97M-D3BJ WB97M-D4 WB97M-D4REV WB97X-2 WB97M(2) WB97X-3C")
_family("B2PLYP", "B2PLYP B2GP-PLYP B2T-PLYP B2NC-PLYP B2K-PLYP mPW2PLYP WB2PLYP WB2GP-PLYP SCS-WB2GP-PLYP SOS-WB2GP-PLYP SCS-B2GP-PLYP21 SOS-B2GP-PLYP21 SCS-B2PLYP21 SOS-B2PLYP21")
_family("DSD", "DSD-PBEB95 DSD-BLYP DSD-PBEP86 DSD-BLYP/2013 DSD-PBEP86/2013 REVDSD-PBEP86/2021 REVDSD-PBEP86-D4/2021")
_family("DOD", "REVDOD-PBEP86/2021 REVDOD-PBEP86-D4/2021")
_family("QIDH", "PBE-QIDH R2SCAN-QIDH SCS-PBE-QIDH SOS-PBE-QIDH RSX-QIDH SCS-RSX-QIDH SOS-RSX-QIDH")
_family("RSX", "RSX-QIDH RSX-0DH SCS-RSX-QIDH SOS-RSX-QIDH")
_family("HF", "HF HF-3c")
_family("MP2", "MP2 F12-MP2 RI-MP2 RIJKMP2 SCS-MP2 DLPNO-MP2")
_family("MP", "MP3 MP4 " + " ".join(FAMILIES["MP2"]))
_family("CCSD", "CCSD CCSD(T) DLPNO-CCSD DLPNO-CCSD(T) DLPNO-CCSD(T1)")
_family("CC", "CC2 CC3 CCSDT " + " ".join(FAMILIES["CCSD"]))
_family("CI", "CISD CISDT FCI")
_family("CAS", "CASSCF")
_family("RAS", "RASSCF")
_family("NEVPT2", "NEVPT2 FIC-NEVPT2 DLPNO-NEVPT2 QD-NEVPT2")
_family("CASPT2", "CASPT2 CASPT2-K")
_family("3c", "HF-3c B97-3C R2SCAN-3C PBEH-3C B3LYP-3C WB97X-3C")
_family("MNDO", "MNDO AM1 PM3 MNDOD PM6")
_family("ZINDO", "ZINDO/1 ZINDO/2 ZINDO/S")
_family("ZNDDO", "ZNDDO/1 ZNDDO/2")
_family("GFN-xTB", "GFN0-xTB GFN1-xTB GFN2-xTB")
_family("ROCIS", "ROCIS ROCIS/DFT")
_family("STEOM-CCSD", "STEOM-CCSD DLPNO-STEOM-CCSD")
for name, method in (("MR-CI","MRCI"),("DDCI","DDCI3"),("CEPA","CEPA/1"),("RPA","RI-RPA")):
    _family(name,method)
for key in "ORMAS DMRG MR-EOM-CC QCISD CPF g-xTB GFN-FF SURFF EOM-CCSD".split():
    _family(key,key)
MEMBERSHIP = {name:tuple(k for k, methods in FAMILIES.items() if name in methods) for name in NAMES}
ALIASES = {"CASPT2K":"CASPT2-K","KPR2SCAN":"KPR2SCAN50","SCAN":"SCANFUNC","SC-NEVPT2":"NEVPT2","RIJK-MP2":"RIJKMP2",
           "M06-2X":"M062X", "M06-L":"M06L", "RPAC":"RI-RPA"}


def norm(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("ω","w").replace("κ","k")
    return "".join(c for c in text if c.isalnum())


def display(m):
    return {"SCANFUNC":"SCAN","M062X":"M06-2X","RIJKMP2":"RIJK-MP2",
            "R2SCAN-3C":"r²SCAN-3c","WB97M(2)":"ωB97M(2)"}.get(m,m)


def _aliases(m):
    yield m
    yield display(m)
    yield from (a for a,v in ALIASES.items() if v == m)
    if m in D3:
        yield m+" D3BJ"
    if m in LIBXC:
        yield "LibXC("+m+")"
    if m=="HF":
        yield "Hartree-Fock"


FORMS = {m:tuple(norm(s) for s in _aliases(m)) for m in NAMES}
CANON = {norm(k):k for k in NAMES}
CANON.update({norm(k):v for k,v in ALIASES.items()})


def label(key):
    return labels().get(key,key)


@lru_cache(maxsize=160)
def search_terms(key):
    return tuple(norm(s) for s in (key, labels("zh_CN").get(key,key),
                                   labels("en_US").get(key,key)))


def ranked(query="", category="", theory="", family="", excited=False):
    q = norm(query)
    results = []
    for m in NAMES:
        kind = TYPES[m]
        if (m in EXCITED and not excited or category and GROUPS[m] != category
                or theory and kind != theory or family and m not in FAMILIES[family]):
            continue
        score = 0
        if q:
            score = min(0 if v==q else 1 if v.startswith(q) else 2 if q in v else 3 for v in FORMS[m])
            if score==3 and not any(q in alias for k in (*MEMBERSHIP[m],kind,GROUPS[m]) for alias in search_terms(k)):
                continue
        results.append((score,m))
    return [m for _,m in sorted(results,key=lambda x:x[0])]


def needs_auxc(method):
    return (TYPES.get(method) in ("double","rdouble") and method!="WB97M(2)"
            or method in {"RI-MP2","RIJKMP2","DLPNO-MP2","RI-RPA","DLPNO-CCSD",
                          "DLPNO-CCSD(T)","DLPNO-CCSD(T1)"})


def issue(m, version, cfg=None):
    if m == "PM6":
        return tr("需外部程序。请配置 MOPAC 外部接口或改用 PM3。")
    if not version_supports(version, METHOD_MIN_VERSION.get(m)):
        from .data import version_message
        return version_message(m, version, METHOD_MIN_VERSION[m])
    if m in DRAFT:
        return tr("此方法需要专用输入块，暂不支持直接运行。")
    if cfg is None:
        return ""
    if cfg.get("libxc") and (m not in LIBXC or not version_supports(version, "6.1")):
        return tr("此方法或版本不支持 LibXC，请切换为内置实现。")
    if m in ACTIVE:
        e, n = int(cfg.get("active_electrons",0)), int(cfg.get("active_orbitals",0))
        spin = int(cfg.get("mult",1))-1
        if min(e,n)<=0 or not spin<=e<=2*n-spin or (e-spin)%2 or e>cfg.get("total_electrons",e):
            return tr("请填写与多重度相符的活性电子数和轨道数。")
    if m in EXCITED and cfg.get("task") != "tddft":
        return tr("请选择激发态任务，或更换计算方法。")
    if m == "WB97M(2)" and cfg.get("task")!="sp":
        return tr("ωB97M(2) 需要两步单点计算，请切换到单点能。")
    return ""
