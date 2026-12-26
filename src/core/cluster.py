"""Site-specific scheduler templates. No local shell or secrets in command arguments."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import re
import shlex
import subprocess
import threading
import uuid

from core import settings
from core.i18n import tr
from core.ssh_monitor import (
    SSHProfile, SSHConfigurationError, SSHError, _identity, _command, _connection_error, _NO_WIN, remote_path,
)

PRESETS = {
    "Slurm": (
        "sbatch --parsable {script}",
        """squeue -h -u "$(id -un)" -o '%i|%T|%j|%Z|%o|%R'""",
        """sacct -X -n -P -u "$(id -un)" -S now-1day -o JobID,State,JobName,WorkDir,ExitCode""",
        """#!/bin/bash -l
#SBATCH --job-name={job_name}
#SBATCH --nodes=1
#SBATCH --ntasks={cores}
#SBATCH --mem={memory_mb}M
#SBATCH --time={walltime}
{queue_line}
set -e
{orca} {input} > {output} 2>&1
"""),
    "PBS": (
        "qsub {script}",
        'ids=$(qselect -u "$(id -un)") || exit 1; if [ -n "$ids" ]; then qstat -f -F json $ids; fi',
        'ids=$(qselect -x -u "$(id -un)" -s F) || exit 1; if [ -n "$ids" ]; then qstat -xf -F json $ids; fi',
        """#!/bin/bash -l
#PBS -N {job_name}
#PBS -l select=1:ncpus={cores}:mem={memory_mb}mb
#PBS -l walltime={walltime}
{queue_line}
set -e
cd "$PBS_O_WORKDIR"
{orca} {input} > {output} 2>&1
"""),
    "LSF": (
        "bsub < {script}",
        """bjobs -a -u "$(id -un)" -noheader -o "jobid stat job_name sub_cwd command exit_code output_file exit_reason delimiter='|'" """.strip(),
        "",
        """#!/bin/bash -l
#BSUB -J {job_name}
#BSUB -n {cores}
#BSUB -R "span[hosts=1] rusage[mem={memory_mb}MB]"
#BSUB -W {minutes}
{queue_line}
set -e
{orca} {input} > {output} 2>&1
"""),
    "Custom": ("", "", "", "#!/bin/bash -l\nset -e\n{orca} {input} > {output} 2>&1\n"),
}

# Slurm may collapse pending array elements, e.g. 31_[1-10,12%2].
JOB_ID = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_.+\[\]-]{0,127}|[0-9]+_\[[0-9,:%\-]+\])")
_SLOT = re.compile(r"(?<!\$)\{([a-zA-Z_]\w*)\}")
_PRIVATE = re.compile(r"PRIVATE KEY|(?:password|passwd|token|secret)\s*=", re.I)


@dataclass(frozen=True, repr=False)
class Cluster:
    profile: SSHProfile
    kind: str = ""
    workdir: str = "~/OrcaView"
    orca: str = ""
    queue: str = ""
    walltime: str = "24:00:00"
    submit: str = ""
    query: str = ""
    history: str = ""
    script: str = ""
    pattern: str = ""
    output: str = ""
    interval: int = 30
    auto: bool = False

    @classmethod
    def preset(cls, profile, kind):
        if kind not in PRESETS:
            return cls(profile)
        return cls(profile, kind, **dict(zip(("submit", "query", "history", "script"), PRESETS[kind])))

    @classmethod
    def load(cls, profile=None, data=None):
        profile = profile or SSHProfile.load(settings.get("ssh_profile", {}))
        if data is None:
            data = settings.get("ssh_scheduler", {})
        if not isinstance(data, dict) or data.get("endpoint") != [profile.host, profile.port, profile.user]:
            return cls(profile)
        attrs = {f.name: data[f.name] for f in fields(cls)
                 if f.name != "profile" and isinstance(data.get(f.name), str)}
        attrs["auto"] = data.get("auto") is True
        delay = data.get("interval", 30)
        attrs["interval"] = max(10, min(600, delay)) if type(delay) is int else 30
        return cls(profile, **attrs)

    def payload(self, draft=False):
        if not self.kind:
            return {}
        data = asdict(self)
        del data["profile"]
        if not draft and any(_PRIVATE.search(str(x)) or "\x00" in str(x) for x in data.values()):
            raise SSHConfigurationError(tr("请移除脚本或命令中的密钥、口令和令牌。"))
        data["endpoint"] = [self.profile.host, self.profile.port, self.profile.user]
        return data

    def validate(self, *, submit=False, check_file=True):
        self.profile.validate(check_file=check_file)
        if check_file:
            _command(self.profile, self.profile.key_path, batch=True)
        self.payload()
        if self.kind not in PRESETS or not self.query.strip():
            raise SSHConfigurationError(tr("请在设置中选择集群调度器并填写队列查询命令。"))
        if self.output and (not self.output.lower().endswith((".out", ".log"))
                            or set(_SLOT.findall(self.output)) - {"job_name", "job_id"}):
            raise SSHConfigurationError(tr("输出规则请使用 .out 或 .log，可用 {job_name} 和 {job_id}。"))
        if not submit:
            return
        if not self.workdir.strip() or not self.orca.strip():
            raise SSHConfigurationError(tr("请在设置中填写远程工作目录和集群上的 ORCA 可执行文件。"))
        remote_path(self.workdir)
        if not self.orca.startswith("/") or any(ord(c) < 32 for c in self.orca):
            raise SSHConfigurationError(tr("集群 ORCA 程序须使用远程绝对路径。"))
        if not re.fullmatch(r"[\w.-]*", self.queue, re.ASCII) or self.queue.startswith("-"):
            raise SSHConfigurationError(tr("队列名称仅支持字母、数字、点、下划线和短横线。"))
        if not re.fullmatch(r"\d{1,5}:[0-5]\d:[0-5]\d", self.walltime) or not self.minutes:
            raise SSHConfigurationError(tr("时限请填写正的 HH:MM:SS。"))
        if "script" not in _SLOT.findall(self.submit):
            raise SSHConfigurationError(tr("提交命令必须包含 {script}。"))
        if not self.script.startswith("#!") or not {"orca", "input", "output"} <= set(_SLOT.findall(self.script)):
            raise SSHConfigurationError(tr("脚本须以 #! 开头，并包含 {orca}、{input} 和 {output}。"))
        self.render("ov_orca_check", (1, 1500, 1500))

    @property
    def minutes(self):
        h, m, s = map(int, self.walltime.split(":"))
        return h * 60 + m + int(s > 0)

    def render(self, name, resources):
        cores, maxcore, memory = resources
        opts = {"Slurm": "#SBATCH --partition=", "PBS": "#PBS -q ", "LSF": "#BSUB -q "}
        directive = opts[self.kind] + self.queue if self.queue and self.kind in opts else ""
        slots = dict(orca=shlex.quote(self.orca), job_name=name, input="job.inp", output="job.out",
                     script="submit.sh", cores=cores, maxcore=maxcore, memory_mb=(memory * 4 + 2) // 3,
                     queue=self.queue, queue_line=directive, walltime=self.walltime, minutes=self.minutes)

        def replace(m):
            key = m[1]
            if key not in slots or not slots[key] and key == "queue":
                raise SSHConfigurationError(tr("脚本占位符无效或缺少队列名称，请检查模板。"))
            return str(slots[key])
        return _SLOT.sub(replace, self.script), _SLOT.sub(replace, self.submit)


def _exchange(args, data, *, limit=16 * 1024 * 1024, timeout=35):
    """Bound both pipes before allocating a complete response, even on Windows."""
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=_NO_WIN) as proc:
        overflow = threading.Event()
        expired = threading.Event()

        def stop():
            expired.set()
            proc.kill()

        def pump(pipe, buf, max_bytes):
            while block := pipe.read1(65536):
                if len(buf) + len(block) > max_bytes:
                    overflow.set()
                    proc.kill()
                    break
                buf.extend(block)

        timer = threading.Timer(timeout, stop)
        out, err = bytearray(), bytearray()
        readers = [threading.Thread(target=pump, args=(pipe, buf, size), daemon=True)
                   for pipe, buf, size in ((proc.stdout, out, limit), (proc.stderr, err, 128 * 1024))]
        timer.start()
        try:
            for reader in readers:
                reader.start()
            try:
                with proc.stdin:
                    proc.stdin.write(data)
            except BrokenPipeError:
                pass
            proc.wait()
            for reader in readers:
                reader.join()
        finally:
            timer.cancel()
        if expired.is_set():
            raise SSHError(tr("SSH 命令超时或无法连接。"))
        if overflow.is_set():
            raise SSHError(tr("返回的队列过大，请缩短历史范围。"))
        return subprocess.CompletedProcess(args, proc.returncode, out, err)


class _DependencyError(SSHError):
    pass


class _NotSent(SSHError):
    """Failure before the remote scheduler could receive an instruction."""


def execute(profile, program):
    profile.validate()
    try:
        with _identity(profile) as identity:
            proc = _exchange(_command(profile, identity, batch=True), program.encode("utf-8"))
    except (OSError, subprocess.SubprocessError):
        raise SSHError(tr("SSH 命令超时或无法连接。")) from None
    if proc.returncode == 73 and "exit 73" in program:
        raise _DependencyError(tr("集群上的 Hessian 文件缺失或不可读。"))
    if proc.returncode == 74 and "exit 74" in program:
        raise _DependencyError(tr("集群缺少 base64，请改用远程 Hessian 路径。"))
    if proc.returncode == 255:
        message = _connection_error(proc.stderr)
        if any(marker in proc.stderr.lower() for marker in
               (b"host key verification", b"host identification has changed", b"permission denied (publickey",
                b"unprotected private key", b"could not resolve hostname", b"connection refused")):
            raise _NotSent(message)
        raise SSHError(message)
    if proc.returncode:
        raise SSHError(tr("集群命令执行失败（退出码 {n}），请核对命令、环境和目录权限。", n=proc.returncode))
    return proc.stdout.decode("utf-8", "replace")


def submitted_id(kind, response):
    for line in reversed(response.strip().splitlines()):
        value = line.strip()
        if kind == "Slurm":
            m = re.fullmatch(r"(?:Submitted batch job )?(\d+)(?:;[^\s;]+)?", value)
        elif kind == "LSF":
            m = re.match(r"Job <(\d+)>", value)
        elif kind == "PBS":
            m = re.fullmatch(r"(\d+[\w.\[\]-]*)", value)
        else:
            m = JOB_ID.fullmatch(value)
        if m:
            return m[0] if kind == "Custom" else m[1]
    raise SSHError(tr("未识别提交返回的作业号。"))


class UnknownSubmission(SSHError):
    """The command could have reached the scheduler. Never enqueue it for retry."""
    def __init__(self, receipt, name):
        self.receipt = receipt
        super().__init__(tr("提交未确认，请先在队列核对 {name}，避免重复提交。", name=name))


def submit_input(cluster, text, filename, *, dependencies=None, target=None, receipt_source=None):
    from core.orca_scheduler import resource_peaks
    from core.cluster_jobs import Job
    cluster.validate(submit=True)
    if not text.strip() or "\x00" in text or len(text.encode("utf-8")) > 16 * 1024 * 1024:
        raise SSHError(tr("请选择非空且不超过 16 MiB 的文本输入文件。"))
    from core.esd import kind as esd_kind
    original = text
    attachments = ""
    if esd_kind(text):
        from core.esd_input import prepare
        text, attachments = prepare(text, target or filename, dependencies or {})
    nonce = uuid.uuid4().hex
    stem = re.sub(r"[^a-zA-Z0-9_]+", "_", filename)[:20].strip("_")
    name = "ov_orca_" + (stem + "_" if stem else "") + nonce[:10]
    script, command = cluster.render(name, resource_peaks(text))
    base = remote_path(cluster.workdir)
    delimiter = "OV_EOF_" + nonce
    if delimiter in text or delimiter in script:
        raise SSHError(tr("输入文件与上传分隔符冲突。"))
    program = f"""set -e
umask 077
mkdir -p -- {shlex.quote(base)}
cd -- {shlex.quote(base)}
mkdir {name}
cd {name}
{attachments}
cat > job.inp <<'{delimiter}'
{text.rstrip(chr(10))}
{delimiter}
cat > submit.sh <<'{delimiter}'
{script.rstrip(chr(10))}
{delimiter}
chmod 700 submit.sh
printf '%s\\n' 'OV_DIR_{nonce}' "$PWD"
if ( {command} ) </dev/null > .ov-response; then
    mv .ov-response .ov-submitted
    cat .ov-submitted
else
    printf '%s\\n' 'OV_REJECTED_{nonce}'
fi
"""
    from . import submission_receipts as receipts
    record = receipts.begin(cluster, receipt_source, original, name) if receipt_source else None
    try:
        reply = execute(cluster.profile, program).replace("\r\n", "\n")
        directory, response = reply.split("OV_DIR_" + nonce + "\n", 1)[1].split("\n", 1)
        if response.strip() == "OV_REJECTED_" + nonce:
            raise _DependencyError(tr("调度器拒绝提交，请检查脚本和队列设置。"))
        job_id = submitted_id(cluster.kind, response)
    except (_NotSent, SSHConfigurationError):
        receipts.finish(record, "not-sent")
        raise
    except _DependencyError:
        receipts.finish(record, "rejected")
        raise
    except (SSHError, IndexError, ValueError, OSError):
        raise UnknownSubmission(record, name) from None
    try:
        receipts.finish(record, "confirmed", job_id)
    except (OSError, ValueError, SSHError):
        # The job id remains authoritative even if the local history is read-only.
        pass
    return Job(job_id, "SUBMITTED", name, directory, directory + "/job.out")
