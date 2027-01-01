"""Read-only frozen Git/source identity checks for A119/A509.

The trusted caller selects the checkout, Git installation and exact commit.
No packaging or Git mutation. In particular, ignored .py files are not
accepted merely because git status reports clean.
"""
from dataclasses import dataclass
from hashlib import sha1
import importlib.util
from pathlib import Path
import re
import stat
import subprocess
import sys


def _module(name):
    p = Path(__file__).absolute().with_name(name + ".py")
    i = p.lstat()
    if not stat.S_ISREG(i.st_mode) or getattr(i, "st_file_attributes", 0) & 0x400:
        raise ValueError("Unsafe trusted source helper.")
    spec = importlib.util.spec_from_file_location("_a509_" + name, p)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


core = _module("install_candidate")
SHA = re.compile(r"[0-9a-f]{40}")
BUILD_TEMPLATES = {"installer/native_launcher.cpp", "installer/setup.iss"}
HOST_SCRIPTS = {"scripts/" + name for name in (
    "a119_candidate.py", "a119_payload.py", "a119_lease.py",
    "install_candidate.py", "windows_candidate.py")}
INPUT_INDEX = "docs/s33-inputs-win-amd64-py312.json"


def _git(root, args):
    return subprocess.check_output(["git", "-C", str(root.path), *args],
                                   stderr=subprocess.DEVNULL, timeout=60)


def _identity(root, commit, tree):
    core.need(SHA.fullmatch(commit) is not None and SHA.fullmatch(tree) is not None
              and _git(root, ["rev-parse", "HEAD"]).strip() == commit.encode("ascii")
              and _git(root, ["rev-parse", "HEAD^{tree}"]).strip() == tree.encode("ascii")
              and not _git(root, ["status", "--porcelain=v1", "--untracked-files=normal", "--ignore-submodules=none"]),
              "BUILD_SOURCE", "必须是指定的干净冻结 Git 源码及文件树。")


@dataclass(frozen=True)
class FrozenSource:
    root: core.Directory
    commit: str
    tree: str
    files: dict
    payload_names: frozenset

    def check(self):
        self.root.check()
        _identity(self.root, self.commit, self.tree)
        for name, (raw, stamp) in self.files.items():
            core.need(core._read(self.root.path / name, core.MAX_FILE, empty=True) == (raw, stamp),
                      "BUILD_SOURCE_CHANGED", "冻结源码或安装构建资源在检查期间已改变。")
        actual = {p.relative_to(self.root.path).as_posix()
                  for p in (self.root.path / "src" / "engraving").iterdir()
                  if p.suffix.lower() == ".py" or p.name == "senxincraft.ico"}
        core.need(actual == (set(self.payload_names) - core.FILES), "BUILD_SOURCE_CHANGED",
                  "运行源码清单被更改或加入未登记 Python 文件。")

    def compare(self, candidate):
        core.need(set(candidate.payload) == self.payload_names and
                  all(candidate.payload[name] == self.files[name][0] for name in self.payload_names),
                  "BUILD_SOURCE_MISMATCH", "安装源码候选与冻结公开 Git 文件树不一致。")
        self.check()


def capture(source, commit, tree, *, extra=()):
    root = core.Directory.capture(source)
    _identity(root, commit, tree)
    explicit = core.FILES | BUILD_TEMPLATES | HOST_SCRIPTS | set(extra)
    raw = _git(root, ["ls-tree", "-r", "-z", commit, "--", "src/engraving", *sorted(explicit)])
    core.need(len(raw) <= 512 * 1024, "BUILD_SOURCE", "冻结范围文件树超限。")
    expected = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        info, separator, name = row.partition(b"\t")
        fields = info.decode("ascii").split(" ")
        name = name.decode("utf-8")
        if name.startswith("src/engraving/") and name != core.ICON and not name.lower().endswith(".py"):
            continue  # Non-runtime assets are intentionally not packed by S33.
        core.need(separator and len(fields) == 3 and fields[0] in ("100644", "100755")
                  and fields[1] == "blob" and SHA.fullmatch(fields[2])
                  and (name in explicit or core._plain_path(name)) and name not in expected,
                  "BUILD_SOURCE", "冻结文件树有异常成员、链接或不支持的运行文件。")
        expected[name] = fields[2]
    names = frozenset(name for name in expected if core._plain_path(name))
    core.need(explicit <= expected.keys() and core.REQUIRED <= names
              and len(names) <= core.MAX_FILES, "BUILD_SOURCE", "冻结安装资源或源码文件缺失。")
    directory = root.path / "src" / "engraving"
    core._directory(directory)
    actual = {p.relative_to(root.path).as_posix() for p in directory.iterdir()
              if p.suffix.lower() == ".py" or p.name == "senxincraft.ico"}
    core.need(actual == set(names) - core.FILES, "BUILD_SOURCE_MISMATCH",
              "工作树含未登记、被忽略或缺失的运行源码文件。")
    files = {}
    for name, object_id in expected.items():
        local, stamp = core._read(root.path / name, core.MAX_FILE, empty=True)
        # Reuse Git's actual frozen blob; do not normalize line endings or trust
        # checkout filters. Hash the Git-format object as an additional check.
        blob = _git(root, ["cat-file", "blob", object_id])
        digest = sha1(b"blob " + str(len(blob)).encode("ascii") + b"\0" + blob).hexdigest()
        core.need(digest == object_id and local == blob, "BUILD_SOURCE_MISMATCH",
                  "实际文件字节与冻结 Git blob 不符。")
        files[name] = local, stamp
    answer = FrozenSource(root, commit, tree, files, names)
    answer.check()
    return answer
