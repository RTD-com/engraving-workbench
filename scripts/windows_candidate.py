"""S33 Windows per-user entry with a separately trusted portable runtime inventory."""

import argparse
import ctypes
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from zipfile import BadZipFile, ZipFile


def _load_core():
    # -I excludes the script directory. Load only this checkout's fixed sibling.
    path = Path(__file__).absolute().with_name("install_candidate.py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise OSError("Expected the ordinary candidate core script in the explicitly trusted checkout.")
    spec = importlib.util.spec_from_file_location("_engraving_candidate_core", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


core = _load_core()
MAX_FILES, MAX_META = 32_768, 16 * 1024**2
MAX_FILE, MAX_TOTAL = 768 * 1024**2, 4 * 1024**3
SITE = "Lib/site-packages"
PYTHON = "python.exe"
PTH = "python312._pth"
STDLIB = "python312.zip"
# Optional inert catalog: exact bytes from the publisher's x64 3.12.10 embed ZIP.
# It is inventoried data, not a signature verifier or trust anchor.
CATALOG = "python.cat"
CATALOG_SEAL = (574231, "5d85439736ae088d9680b391e2bca55ca7e9cc5b41a12ebe8e2f554506c7e72e")
# The desktop unconditionally imports all three PySide6 modules at startup.
REQUIRED_X64_RUNTIME = (
    PYTHON, "python312.dll",
    f"{SITE}/PySide6/QtCore.pyd", f"{SITE}/PySide6/QtGui.pyd", f"{SITE}/PySide6/QtWidgets.pyd",
)
REQUIRED_RUNTIME = {*REQUIRED_X64_RUNTIME, PTH, STDLIB}
ROOT_FILE = re.compile(r"(?i)(?:pythonw?\.exe|python3(?:12)?\.dll|python312\._pth|python312\.zip|license\.txt|"
                       r"[a-zA-Z_][a-zA-Z_0-9]*\.pyd|vcruntime[0-9_]*\.dll|lib(?:crypto|ssl)-[a-zA-Z_0-9-]+\.dll|"
                       r"sqlite3\.dll|libffi-[0-9]+\.dll)")
DIST_METADATA = re.compile(r"Lib/site-packages/([A-Za-z0-9_.+-]+)\.dist-info/METADATA")
PYWIN32_LAYOUT = {"pywin32.pth", "win32/lib/pywin32_bootstrap.py", "pywin32_system32/pythoncom312.dll",
                  "pywin32_system32/pywintypes312.dll"}
ENV_NAMES = {"SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH",
             "TEMP", "TMP", "USERNAME", "COMPUTERNAME", "OS", "SYSTEMDRIVE", "NUMBER_OF_PROCESSORS",
             "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER"}
LAUNCH_CODE = r"""from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import os, runpy, sys
app, deps, work = sys.argv[1:]
package = Path(app) / "engraving"
spec = spec_from_file_location("engraving", package / "__init__.py", submodule_search_locations=[str(package)])
application = module_from_spec(spec)
sys.path.append(deps)
# The launcher verified this fixed b312 layout. Never interpret .pth or run its bootstrap.
wheel_root = Path(deps)
if (wheel_root / "pywin32.pth").is_file():
    sys.path.extend(str(wheel_root / folder) for folder in ("win32", "win32/lib", "pythonwin"))
    pywin32_dlls = os.add_dll_directory(wheel_root / "pywin32_system32")
sys.modules["engraving"] = application
spec.loader.exec_module(application)
sys.argv = ["engraving.desktop", "--workspace", work]
runpy.run_module("engraving.desktop", run_name="__main__", alter_sys=True)
"""


def _need(ok, code, message):
    core.need(ok, code, message)


def _path(value):
    if type(value) is not str or len(value) > 220:
        return False
    parts = value.split("/")
    if len(parts) > 24 or any(not part or len(part) > 128 or not part.isprintable() or part.endswith((" ", "."))
                               or any(c in part for c in '\\:<>"|?*') or core._device(part) or
                               part.casefold() in ("__pycache__", "pyvenv.cfg") for part in parts):
        return False
    return not any(part in (".", "..") for part in parts)


def _file_allowed(path):
    if not _path(path):
        return False
    if "/" not in path:
        # Do not allow an alternate Python configuration, stdlib override, or bootstrap script in cwd.
        return path == CATALOG or (ROOT_FILE.fullmatch(path) is not None and not path.casefold().startswith("engraving."))
    return (path.startswith(SITE + "/") and not path.casefold().endswith((".pyc", ".pyo", "._pth"))
            and not re.match(r"Lib/site-packages/engraving(?:[./-]|$)", path, re.IGNORECASE))


def _runtime_manifest(raw, lock):
    value = core._read_json(raw)
    _need(type(value) is dict and set(value) == {"schema", "platform", "lock_sha256", "files"}
          and type(value["schema"]) is int and value["schema"] == 1 and value["platform"] == core.PLATFORM
          and core.sha(value["lock_sha256"]), "INVALID_RUNTIME_MANIFEST", "运行环境清单的项目结构或平台不符。")
    _need(value["lock_sha256"] == core.digest(lock), "RUNTIME_LOCK_MISMATCH", "运行环境不属于此版本准确的依赖锁文件。")
    rows = value["files"]
    _need(type(rows) is list and 0 < len(rows) <= MAX_FILES, "INVALID_RUNTIME_MANIFEST", "运行环境文件数量超限。")
    files, aliases, total = {}, set(), 0
    for row in rows:
        _need(type(row) is dict and set(row) == {"path", "bytes", "sha256"} and _file_allowed(row["path"])
              and type(row["bytes"]) is int and 0 <= row["bytes"] <= MAX_FILE and core.sha(row["sha256"]),
              "INVALID_RUNTIME_MANIFEST", "清单包含未批准的运行环境路径、长度或散列。")
        name = row["path"]
        _need(name.casefold() not in aliases, "INVALID_RUNTIME_MANIFEST", "运行环境清单重复或含 Windows 名称混淆。")
        if name == CATALOG:
            _need((row["bytes"], row["sha256"]) == CATALOG_SEAL, "UNKNOWN_PYTHON_CATALOG",
                  "仅可保留已登记的 CPython 官方附带目录文件，不据此认证运行环境。")
        aliases.add(name.casefold())
        files[name] = row["bytes"], row["sha256"]
        total += row["bytes"]
    _need(total <= MAX_TOTAL and REQUIRED_RUNTIME <= files.keys() and list(files) == sorted(files),
          "INVALID_RUNTIME_MANIFEST", "运行环境缺少启动组件、超量或未按实际文件路径排序。")
    _need(0 < files[STDLIB][0] <= 64 * 1024**2, "INVALID_RUNTIME_MANIFEST", "Python 标准库 ZIP 大小无效。")
    dirs = _folders(files)
    keys = [path.casefold() for path in (*dirs, *files)]
    _need(len(set(keys)) == len(keys), "INVALID_RUNTIME_MANIFEST", "文件名与目录名冲突或重叠。")
    return files


def _folders(files):
    return {parent.as_posix() for path in files for parent in Path(path).parents if parent != Path(".")}


def _inventory(directory, files):
    """Strict no-follow inventory; collect only identities, never import from this tree."""
    directory.check()
    wanted_dirs = _folders(files)
    found_files, dirs, dir_ids = {}, set(), {}
    stack = [(directory.path, "")]
    while stack:
        base, prefix = stack.pop()
        for leaf in base.iterdir():
            name = prefix + leaf.name
            info = leaf.lstat()
            if name in wanted_dirs:
                _need(core._regular(info, directory=True), "UNSAFE_RUNTIME_FILE", f"运行环境目录不是普通目录：{name}。")
                dirs.add(name)
                dir_ids[name] = core._identity(info)
                stack.append((leaf, name + "/"))
            else:
                _need(name in files and core._regular(info) and info.st_size == files[name][0],
                      "RUNTIME_INVENTORY_CHANGED", f"有多余、非普通或长度不符的运行环境文件：{name}。")
                found_files[name] = core._stamp(info)
    directory.check()
    for name in sorted(dir_ids, key=lambda n: (n.count("/"), n)):
        info = (directory.path / name).lstat()
        _need(core._regular(info, directory=True) and core._identity(info) == dir_ids[name],
              "UNSAFE_RUNTIME_FILE", f"运行环境目录在清点期间已变化：{name}。")
    _need(files.keys() == found_files.keys() and dirs == wanted_dirs,
          "RUNTIME_INVENTORY_CHANGED", "运行环境中缺少已锁定的文件或子目录。")
    return found_files


def _hash_file(path, stamp, size, expected, *, check_parent=True):
    if check_parent:
        core._directory(path.parent)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    initial = path.lstat()
    _need(core._regular(initial) and core._stamp(initial) == stamp,
          "RUNTIME_INVENTORY_CHANGED", f"运行环境打开前已变化：{path.name}。")
    hashing = sha256()
    with os.fdopen(os.open(path, flags), "rb") as stream:
        initial_handle = os.fstat(stream.fileno())
        _need(core._regular(initial_handle) and core._stamp(initial_handle, cross=True) == core._stamp(initial, cross=True),
              "RUNTIME_INVENTORY_CHANGED", f"运行环境打开的句柄已改变：{path.name}。")
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            _need(bool(chunk), "RUNTIME_INVENTORY_CHANGED", f"运行环境提前结束：{path.name}。")
            hashing.update(chunk)
            remaining -= len(chunk)
        handle_stamp = core._stamp(initial_handle)
        _need(not stream.read(1) and core._stamp(os.fstat(stream.fileno())) == handle_stamp
              and core._stamp(path.lstat()) == stamp and hashing.hexdigest() == expected,
              "RUNTIME_FILE_MISMATCH", f"运行环境的真实文件与独立清单不一致：{path.name}。")
    return handle_stamp


def _known_bytes(directory, files, name, limit):
    raw, _ = core._read(directory.path / name, limit)
    _need((len(raw), core.digest(raw)) == files[name], "RUNTIME_FILE_MISMATCH", f"核对语义时文件已变化：{name}。")
    return raw


def _windows_x64(raw):
    if len(raw) < 128 or raw[:2] != b"MZ":
        return False
    pe = struct.unpack_from("<I", raw, 60)[0]
    return (64 <= pe <= len(raw) - 26 and raw[pe:pe+4] == b"PE\0\0"
            and struct.unpack_from("<H", raw, pe+4)[0] == 0x8664
            and struct.unpack_from("<H", raw, pe+24)[0] == 0x20B)


def _pywin32_paths(files):
    return PYWIN32_LAYOUT <= set(files) and all(
        any(re.fullmatch(rf"{stem}(?:\.cp312-win_amd64)?\.pyd", path) for path in files)
        for stem in ("win32/win32api", "pythonwin/win32ui"))


def _verify_pywin32(directory, files):
    marker = f"{SITE}/pywin32.pth"
    if marker not in files:
        return  # Earlier explicit runtime manifests may not expose optional native pywin32 paths.
    relative = [name[len(SITE)+1:] for name in files if name.startswith(SITE + "/")]
    _need(_pywin32_paths(relative), "UNSUPPORTED_PYWIN32_LAYOUT", "pywin32 b312 便携文件布局不完整。")
    raw = _known_bytes(directory, files, marker, 4096)
    actions = [line.strip() for line in raw.splitlines() if line.strip() and not line.lstrip().startswith(b"#")]
    _need(actions == [b"win32", br"win32\lib", b"pythonwin", b"import pywin32_bootstrap"],
          "UNSUPPORTED_PYWIN32_LAYOUT", "不执行 PyWin32 .pth；它必须与所支持的 b312 固定路径声明一致。")
    for member in relative:
        if member in {"pywin32_system32/pythoncom312.dll", "pywin32_system32/pywintypes312.dll"} or re.fullmatch(
                r"(?:win32/win32api|pythonwin/win32ui)(?:\.cp312-win_amd64)?\.pyd", member):
            _need(_windows_x64(_known_bytes(directory, files, f"{SITE}/{member}", 32 * 1024**2)),
                  "INVALID_RUNTIME_ABI", "pywin32 便携组件不是相同目标的 Windows x64。")


def _python_layout(directory, files, lock):
    for name in REQUIRED_X64_RUNTIME:
        _need(_windows_x64(_known_bytes(directory, files, name, 32 * 1024**2)), "INVALID_RUNTIME_ABI",
              f"运行环境必须使用 Windows x64 的 CPython 3.12 布局：{name}。")
    ph = _known_bytes(directory, files, PTH, 1024)
    try:
        enabled = [line.strip() for line in ph.decode("ascii").splitlines() if line.strip() and not line.lstrip().startswith("#")]
    except UnicodeError:
        enabled = []
    _need(enabled == [STDLIB, "."], "INVALID_RUNTIME_BOOTSTRAP",
          "运行环境 ._pth 只允许 python312.zip 和 .，不启用 site、外部路径或旧环境。")
    try:
        # Raw ZIP SHA already checked. Don't import/extract stdlib during validation.
        with ZipFile(directory.path / STDLIB) as stdlib:
            entries = stdlib.namelist()
            names = set(entries)
            required = ("encodings/__init__", "runpy", "importlib/__init__")
            valid = (len(entries) == len(names) <= 4096
                     and all(name + ".pyc" in names or name + ".py" in names for name in required)
                     and not any(re.match(r"engraving(?:[/\.]|$)", name, re.IGNORECASE) for name in names))
    except (OSError, BadZipFile, ValueError):
        valid = False
    _need(valid, "INVALID_RUNTIME_BOOTSTRAP", "隔离启动所需的标准库索引不完整。")
    expected = core._pins(lock.decode("utf-8").splitlines())
    actual = {}
    for name in files:
        match = DIST_METADATA.fullmatch(name)
        if match is None:
            _need(not (name.endswith(".dist-info/METADATA") or ".dist-info/" in name and name.endswith("/METADATA")),
                  "RUNTIME_DEPENDENCIES_CHANGED", "运行环境包元数据不在固定的依赖根。")
            continue
        msg = BytesParser(policy=policy.default).parsebytes(_known_bytes(directory, files, name, 1024 * 1024), headersonly=True)
        names, versions = msg.get_all("Name", []), msg.get_all("Version", [])
        _need(len(names) == len(versions) == 1, "RUNTIME_DEPENDENCIES_CHANGED", f"包缺少唯一名称或版本：{name}。")
        try:
            item = core._pins([f"{names[0]}=={versions[0]}"])
        except core.CandidateError as exc:
            raise core.CandidateError("RUNTIME_DEPENDENCIES_CHANGED", f"运行包名称或版本无效：{name}。") from exc
        key, value = next(iter(item.items()))
        normalized_folder = re.sub(r"[-_.]+", "-", match[1]).lower()
        _need(key not in actual and normalized_folder == re.sub(r"[-_.]+", "-", f"{key}-{value}").lower(),
              "RUNTIME_DEPENDENCIES_CHANGED", f"运行包重复或目录与包元数据不同：{name}。")
        actual[key] = value
    _need(actual == expected, "RUNTIME_DEPENDENCIES_CHANGED", "实际 site-packages 包名和版本与完整锁不一致。")
    if f"{SITE}/pywin32.pth" in files:
        _need(actual.get("pywin32") == "312", "UNSUPPORTED_PYWIN32_LAYOUT", "固定 PyWin32 布局只接受锁定的 b312。")
        _verify_pywin32(directory, files)
    return len(actual)


@dataclass(frozen=True)
class RuntimeProof:
    directory: core.Directory
    files: dict
    stamps: dict
    handle_stamps: dict
    manifest_path: Path
    manifest_stamp: tuple
    manifest_sha256: str
    lock_sha256: str
    dependency_count: int

    def check(self):
        self.directory.check()
        _need(_inventory(self.directory, self.files) == self.stamps
              and core._stamp(self.manifest_path.lstat()) == self.manifest_stamp,
              "RUNTIME_INVENTORY_CHANGED", "运行环境文件或清单已在本次查验后变化。")
        if core.WINDOWS:
            # Windows lstat may show only creation time. Compare handle stamps
            # as well to detect writes that restored the public mtime.
            for name, stamp in self.handle_stamps.items():
                path = self.directory.path / name
                descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
                try:
                    current = os.fstat(descriptor)
                    _need(core._regular(current) and core._stamp(current) == stamp, "RUNTIME_INVENTORY_CHANGED",
                          f"运行环境的实际文件句柄已在核对后变化：{name}。")
                finally:
                    os.close(descriptor)
            self.directory.check()

    def info(self):
        return {"runtime_sha256": self.manifest_sha256, "lock_sha256": self.lock_sha256,
                "runtime_file_count": len(self.files), "dependency_count": self.dependency_count,
                "platform": dict(core.PLATFORM)}


def verify_runtime(runtime, manifest_path, expected, lock, *, disjoint=(), _owned_area=None):
    directory = core.Directory.capture(runtime)
    path = core._literal(manifest_path)
    protected = [core.Directory.capture(parent) for parent in disjoint]
    manifest_parents = core._directory_keys(path.parent)
    # The A119 installed-program manager may use a separately verified,
    # explicitly chosen ordinary fixed-volume product root. The legacy CLI
    # never supplies this private argument and retains its LocalAppData limit.
    inside_owned = False
    if _owned_area is not None:
        _owned_area.check()
        inside_owned = (directory.path != _owned_area.path and directory.path.is_relative_to(_owned_area.path)
                        and _owned_area.key in core._directory_keys(directory.path)
                        and _owned_area.key in manifest_parents)
    _need((core._local_user_root(directory.path) or inside_owned) and directory.key not in manifest_parents
          and all(core._independent(directory, parent) and parent.key not in manifest_parents for parent in protected),
          "UNSAFE_RUNTIME_PATH", "运行环境须在独立的每用户目录，清单不能放在运行环境、安装根或用户工作区内。")
    raw, stamp = core._read(path, MAX_META)
    _need(core.sha(expected) and core.digest(raw) == expected,
          "RUNTIME_SHA_MISMATCH", "独立取得的运行环境清单 SHA-256 不匹配。")
    files = _runtime_manifest(raw, lock)
    actual = _inventory(directory, files)
    handles = {name: _hash_file(directory.path / name, actual[name], size, entry_hash, check_parent=False)
               for name, (size, entry_hash) in files.items()}
    count = _python_layout(directory, files, lock)
    proof = RuntimeProof(directory, files, actual, handles, path, stamp, expected, core.digest(lock), count)
    proof.check()
    return proof


def _disjoint(manager):
    return (manager.root.path, manager.workspace.path)


def _installed(manager, name, snapshot):
    state, _, versions = snapshot
    _need(core.version(name) and name in state["versions"], "UNKNOWN_VERSION", "没有该已登记的活动或回滚版本。")
    record = state["versions"][name]
    manager._verify_version(versions, name, record)
    source = core.Directory.capture(versions.path / name)
    raw, _ = core._read(source.path / core.MANIFEST, core.MAX_META)
    _need(core.digest(raw) == record["manifest_sha256"], "INSTALLED_MISMATCH", "已安装清单在核对过程中改变。")
    manifest = core._manifest(raw)
    lock_entry = next(item for item in manifest["files"] if item["path"] == "requirements.lock")
    lock, _ = core._read(source.path / "requirements.lock", core.MAX_FILE)
    _need(core.digest(lock) == lock_entry["sha256"], "INSTALLED_MISMATCH", "已安装锁文件在核对过程中改变。")
    return source, lock


def install(manager, package, package_hash, runtime, manifest, runtime_hash):
    loaded = core.verify_package(package, package_hash)
    proof = verify_runtime(runtime, manifest, runtime_hash, loaded.payload["requirements.lock"], disjoint=_disjoint(manager))
    result = manager.install(package, package_hash, before_activation=proof.check)
    return result | proof.info()


def rollback(manager, selected, runtime, manifest, runtime_hash):
    _, lock = _installed(manager, selected, manager.load())
    proof = verify_runtime(runtime, manifest, runtime_hash, lock, disjoint=_disjoint(manager))
    return manager.rollback(selected, before_activation=proof.check) | proof.info()


def _launch_env(directory, environ):
    # No user PATH, PYTHON*, QT*, DLL or plugin search settings are inherited.
    env = {key.upper(): value for key, value in environ.items() if key.upper() in ENV_NAMES}
    trusted_paths = [str(directory.path)]
    if core.WINDOWS:
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
        _need(0 < length < len(buffer), "MISSING_WINDOWS_ROOT", "系统未返回有效的 Windows 目录。")
        system = core.Directory.capture(buffer.value).path
        env["SYSTEMROOT"] = env["WINDIR"] = str(system.parent)
        trusted_paths.append(str(system))
    env["PATH"] = os.pathsep.join(trusted_paths)
    return env


def launch(manager, runtime, manifest, runtime_hash, *, spawn=None, environ=None):
    if spawn is None:
        _need(core.WINDOWS, "WINDOWS_REQUIRED", "实际启动只支持 Windows；开发测试只使用执行替身。")
        spawn = subprocess.Popen
    with manager.locked():
        snapshot = manager.load()
        version = snapshot[0]["active"]
        _need(version is not None, "NO_ACTIVE_VERSION", "没有活动版本，请先核对候选并安装或回滚。")
        source, lock = _installed(manager, version, snapshot)
        proof = verify_runtime(runtime, manifest, runtime_hash, lock, disjoint=_disjoint(manager))
        environment = _launch_env(proof.directory, os.environ if environ is None else environ)
        argv = [str(proof.directory.path / PYTHON), "-I", "-S", "-B", "-X", "utf8", "-c", LAUNCH_CODE,
                str(source.path / "src"), str(proof.directory.path / SITE), str(manager.workspace.path)]
        # Serialize against manager activation until process creation, not for
        # the lifetime of the desktop. Recheck source after lengthy runtime I/O.
        manager.guard()
        current, state_bytes, versions = manager.load()
        _need(state_bytes == snapshot[1], "INSTALL_STATE_CHANGED", "启动前活动版本已改变。")
        manager._verify_version(versions, version, current["versions"][version])
        source.check()
        proof.check()
        process = spawn(argv, cwd=source.path, env=environment, shell=False)
    return {"status": "desktop_exited", "active": version, "exit_code": process.wait()} | proof.info()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("verify-package", "check-runtime", "init", "status", "install", "rollback", "uninstall", "launch"):
        choice = sub.add_parser(name)
        if name not in ("verify-package", "check-runtime"):
            choice.add_argument("--root", required=True)
            choice.add_argument("--workspace", required=True)
        if name in ("verify-package", "check-runtime", "install"):
            choice.add_argument("--package", required=True)
            choice.add_argument("--sha256", required=True)
        if name in ("check-runtime", "install", "rollback", "launch"):
            choice.add_argument("--runtime", required=True)
            choice.add_argument("--runtime-manifest", required=True)
            choice.add_argument("--runtime-sha256", required=True)
        if name == "rollback":
            choice.add_argument("--version", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in ("verify-package", "check-runtime"):
            loaded = core.verify_package(args.package, args.sha256)
            answer = loaded.info() | {"status": "verified"}
            if args.command == "check-runtime":
                answer |= verify_runtime(args.runtime, args.runtime_manifest, args.runtime_sha256,
                                         loaded.payload["requirements.lock"]).info() | {"status": "runtime_verified"}
        else:
            manager = core.InstallRoot(args.root, args.workspace)
            if args.command == "init":
                answer = manager.initialize()
            elif args.command == "status":
                answer = manager.report()
            elif args.command == "uninstall":
                answer = manager.uninstall()
            else:
                rt = (args.runtime, args.runtime_manifest, args.runtime_sha256)
                if args.command == "install":
                    answer = install(manager, args.package, args.sha256, *rt)
                elif args.command == "rollback":
                    answer = rollback(manager, args.version, *rt)
                else:
                    answer = launch(manager, *rt)
    except (core.CandidateError, OSError) as exc:
        code = exc.code if isinstance(exc, core.CandidateError) else "INSTALL_IO"
        print(json.dumps({"status": "refused", "code": code, "message": str(exc)}, ensure_ascii=True))
        return 1
    print(json.dumps(answer, ensure_ascii=True))
    return answer.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
