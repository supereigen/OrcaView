"""Wavefunction tools and environment selection. No GBW interpretation."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from . import settings
from .cancellation import checkpoint
from .i18n import tr

FORMATS = {"molden": ".molden.input", "emolden": ".molden.input", "mkl": ".mkl"}
WAVES = (".gbw", ".qro", ".uno", ".uco")
MOLDEN = (".molden.input", ".molden", ".emolden")
VERSION = re.compile(r"\b(?:ORCA\s+(?:Program\s+)?Version|Program\s+Version|orca_2mkl\s+version)\s*[:=]?\s*(\d+\.\d+(?:\.\d+)?)", re.I)
BLOCK = 1024 * 1024


@dataclass(frozen=True)
class Tool:
    name: str = ""
    mode: str = "local"
    path: str = ""
    version: str = ""
    verified: str = ""
    distro: str = ""
    site: str = ""
    init: str = ""
    workdir: str = ""
    queue: str = ""
    direct: bool = False
    timeout: int = 300
    wait: int = 3600
    keep: bool = True

    @classmethod
    def load(cls, data):
        base = cls()
        return cls(**{f.name: data[f.name] for f in fields(cls)
                      if isinstance(data, dict) and type(data.get(f.name)) is type(getattr(base, f.name))})

    def payload(self):
        return asdict(self)


@dataclass
class Request:
    source: str
    tool: Tool | None = None
    fmt: str = "molden"
    remote: bool = False
    confirmed: bool = False
    cluster: object = None
    existing: bool = False
    save: str = ""
    open_result: bool = True
    retry: str = ""
    version: str = ""
    size: int = 0
    save_target: object = None


@dataclass
class Result:
    mode: str = "local"
    stage: str = "inspect"
    category: str = ""
    code: int | None = None
    seconds: float = 0
    detail: str = ""
    path: str = ""
    parsed: object = None
    retry: str = ""
    job: str = ""
    cached: bool = False

    @property
    def ok(self):
        return not self.category and bool(self.path)

    @property
    def retryable(self):
        return self.category not in ("host", "cancelled", "unsupported", "mismatch", "insufficient")


class Failure(Exception):
    def __init__(self, category, detail="", code=None):
        self.category, self.detail, self.code = category, detail, code
        super().__init__(category)


def message(category):
    return {
        "missing": tr("未找到 orca_2mkl。请选择工具、切换环境或打开已有 Molden。"),
        "busy": tr("该文件正在转换，请等待当前任务完成。"),
        "ambiguous": tr("有多个匹配工具，请选择一个。"),
        "source": tr("源文件不可读或为空，请检查文件和权限。"),
        "changed": tr("源文件已变化，请等待写入完成后重试。"),
        "unsupported": tr("已保留文件。当前无法显示此基函数，可改用 Cube。"),
        "invalid": tr("本次没有生成完整可读的轨道文件，请检查工具和格式。"),
        "runtime": tr("工具无法运行，请检查运行库和环境初始化。"),
        "permission": tr("访问被拒绝，请检查目录及程序权限。"),
        "storage": tr("写入失败，请检查剩余空间和目录权限。"),
        "timeout": tr("转换超时，可调整时限后重试。"),
        "version": tr("工具报告版本不兼容，请选择计算时使用的版本。"),
        "exit": tr("工具未能读取文件，可尝试计算时使用的版本。"),
        "wsl": tr("WSL 不可用，请检查发行版和路径。"),
        "mismatch": tr("轨道与当前结果不匹配，已保留原结果。可单独打开。"),
        "insufficient": tr("缺少可核对的几何或能级信息，请单独打开。"),
        "ssh": tr("SSH 连接中断，请核对连接后继续。"),
        "host": tr("主机指纹未验证或已变化，请先向管理员核实。"),
        "auth": tr("身份验证失败，请检查站点和密钥。"),
        "consent": tr("需要确认站点、文件和执行方式。"),
        "scheduler": tr("请检查站点的调度器、脚本和执行权限。"),
        "rejected": tr("调度器拒绝了任务，请检查队列和资源。"),
        "receipt": tr("回执待确认。请重新连接核对，勿重复提交。"),
        "waiting": tr("等待已暂停。远程作业可能仍在运行，可重新连接。"),
        "cancelled": tr("已取消"),
    }.get(category, tr("操作失败，请核对配置。"))


def stage_text(stage):
    return {"inspect": tr("检查波函数"), "copy": tr("准备文件"),
            "convert": tr("转换波函数"), "parse": tr("核验轨道"),
            "connect": tr("连接站点"), "upload": tr("上传文件"),
            "submit": tr("提交转换"), "queue": tr("等待队列"),
            "download": tr("下载文件"), "save": tr("保存轨道"),
            "match": tr("核对计算结果")}.get(stage, stage)


def site_config(name=""):
    from .cluster import Cluster, SSHProfile
    if not name:
        return Cluster.load()
    entry = settings.get("ssh_presets", {}).get(name)
    if not entry or len(entry) != 2:
        raise Failure("auth")
    return Cluster.load(SSHProfile.load(entry[0]), entry[1])


def for_site(cluster):
    """Never reuse another login's initialization commands for a monitored job."""
    from .wave_remote import endpoint
    options = []
    for tool in tools():
        if tool.mode != "ssh":
            continue
        try:
            if endpoint(site_config(tool.site)) == endpoint(cluster):
                options.append(tool)
        except Failure:
            continue
    preferred = settings.get("wave_default", "")
    return sorted(options, key=lambda tool: tool.name != preferred)


def executable(path):
    if not path:
        return ""
    p = Path(path)
    for f in ([p / "orca_2mkl.exe", p / "orca_2mkl"] if p.is_dir() else [p]):
        if f.is_file() and f.name.lower() in ("orca_2mkl.exe", "orca_2mkl"):
            return str(f.absolute())
    return ""


def default_local():
    from . import orca_discovery
    path = (executable(settings.resolve_orca_dir()) or executable(os.environ.get("ORCA_DIR"))
            or executable(os.environ.get("ORCA_PATH")) or executable(os.environ.get("ORCA_HOME"))
            or executable(orca_discovery.detect_best_orca_dir(prefer_local=True))
            or shutil.which("orca_2mkl"))
    return Tool(path=path or "")


def tools():
    return [Tool.load(t) for t in settings.get("wave_tools", []) if isinstance(t, dict)]


def calc_version(file):
    try:
        with Path(file).with_suffix(".out").open("rb") as stream:
            match = VERSION.search(stream.read(65536).decode("ascii", "ignore"))
            return match[1] if match else ""
    except OSError:
        return ""


def identity(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def tool_stamp(tool):
    if tool.mode == "local":
        try:
            p = Path(executable(tool.path))
            st = p.stat()
            return identity((p, st.st_size, st.st_mtime_ns)) if p.is_file() else ""
        except OSError:
            return ""
    return identity((tool.path, tool.mode, tool.distro, tool.site, tool.init))


def select_tool(version):
    entries = tools()
    default = next((t for t in entries if t.name == settings.get("wave_default", "")), None)
    usable = [t for t in entries if t.mode == "local" and executable(t.path)]
    matching = [t for t in usable if t.version and t.version == version and t.verified and t.verified == tool_stamp(t)]
    if len(matching) > 1 and default not in matching:
        raise Failure("ambiguous")
    if matching:
        return default if default in matching else matching[0]
    if default:
        return default
    if version:
        from . import orca_discovery
        cached = [inst for rec in (settings.get("orca_installations", []) or [])
                  if (inst := orca_discovery.OrcaInstallation.load(rec)) is not None]
        if cached:
            matched = orca_discovery.match_orca_2mkl_for_version(version, cached)
            if matched is not None:
                if matched.env == "wsl":
                    return Tool(mode="wsl", path=matched.path.rstrip("/") + "/orca_2mkl",
                                version=matched.version, distro=matched.distro)
                exe = executable(matched.path)
                if exe:
                    return Tool(mode="local", path=exe, version=matched.version)
    original = default_local()
    if original.path:
        return original
    last = settings.get("wave_last", "")
    known = [t for t in usable if t.name == last or t.verified and t.verified == tool_stamp(t)]
    if known:
        return next((t for t in known if t.name == last), known[0])
    if settings.get("wsl_orca_dir", ""):
        return Tool(
            mode="wsl",
            path=settings.get("wsl_orca_dir").rstrip("/") + "/orca_2mkl",
            distro=str(settings.get("wsl_distro", "") or "").strip(),
        )
    return original


def command(tool, work, args):
    if tool.mode == "local":
        exe = executable(tool.path)
        if not exe:
            raise Failure("missing")
        return [exe, *args]
    if tool.mode != "wsl" or not (wsl := shutil.which("wsl.exe")):
        raise Failure("wsl")
    if not tool.path.startswith("/") or not re.fullmatch(r"[\w .-]*", tool.distro):
        raise Failure("wsl")
    # WSL maps the Windows working directory itself. No shell or drive assumptions.
    return [wsl, *(["--distribution", tool.distro] if tool.distro else []),
            "--cd", str(Path(work).absolute()), "--exec", tool.path, *args]


def arguments(suffix, fmt):
    if fmt not in FORMATS or suffix not in WAVES:
        raise Failure("source")
    if suffix == ".gbw":
        return ["input", "-" + fmt]
    return ["input" + suffix, "input" + FORMATS[fmt], "-" + fmt, "-anyorbs"]


def classify(text, code):
    """Only retain known diagnostic fragments. Raw output can include molecule data."""
    for category, pattern in (
            ("version", r"incompatible (?:gbw |file )?version|version mismatch|different ORCA version|unsupported (?:gbw |file )?version"),
            ("permission", r"permission denied|access is denied"),
            ("storage", r"no space left on device|disk full"),
            ("runtime", r"error while loading shared libraries|missing dll|cannot load library"),
            ("missing", r"command not found|no such file or directory"),
            ("exit", r"failed to read|unexpected end of file|invalid format|error reading|aborting")):
        if m := re.search(pattern, text, re.I):
            return Failure(category, m[0][:120], code)
    category = {124: "timeout", 126: "permission", 127: "missing", 3221225781: "runtime"}.get(code, "exit")
    return Failure(category, "", code)


def local_run(tool, work, args, *, test=False):
    cmd = command(tool, work, args)
    with tempfile.TemporaryFile(dir=work) as log:
        try:
            with subprocess.Popen(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                try:
                    end = time.monotonic() + (10 if test else max(1, tool.timeout))
                    while proc.poll() is None:
                        checkpoint()
                        if time.monotonic() >= end:
                            raise Failure("timeout")
                        time.sleep(.08)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        except FileNotFoundError:
            raise Failure("missing") from None
        except PermissionError:
            raise Failure("permission") from None
        except OSError:
            raise Failure("runtime") from None
        log.seek(max(0, log.tell() - 16384))
        text = log.read(16384).decode(errors="replace")
        if proc.returncode and (not test or not re.search(r"orca_2mkl|usage|program version", text, re.I)):
            raise classify(text, proc.returncode)
        return text


def probe(tool, connection_only=False, cluster=None):
    if tool.mode == "ssh":
        from .wave_remote import check_tool
        text = check_tool(tool, connection_only, cluster)
    else:
        with tempfile.TemporaryDirectory() as work:
            text = local_run(tool, work, [], test=True)
    match = VERSION.search(text)
    return match[1] if match else ""
