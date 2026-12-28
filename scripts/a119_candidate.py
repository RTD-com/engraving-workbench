"""Transactional A119 installer/launch/uninstall manager.

The production entry is the checked native installer; this module is not an
external Python prerequisite for end users. Only ordinary fixed local volumes
and explicitly selected independent program/workspace roots are accepted.
"""
from contextlib import contextmanager
import argparse
import ctypes
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4


def _load(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Unsafe bundled module.")
    spec = importlib.util.spec_from_file_location("installer_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


payload = _load("a119_payload")
locks = _load("a119_lease")
core, win, need = payload.core, payload.win, payload.need
STATE = ".engraving-a119.json"
LEASE = ".engraving-a119.lease"
REGKEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EngravingWorkbench.A119"
APP = "精雕 AI 工作台"
MAX_ROWS = 65_536
MAX_VERSIONS = 16
# S33 small package metadata and the installed per-file ledger are different.
# The reviewed runtime alone contains thousands of entries; keep a separate,
# explicit bounded limit for this ledger, used consistently by every reader.
MAX_STATE = 32 * 1024**2


def _id(x):
    return type(x) is list and len(x) == 3 and all(type(n) is int and n >= 0 for n in x)


def _present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _safe_rel(name):
    if type(name) is not str or not name or "\\" in name or name.startswith("/") or "//" in name:
        return False
    return all(part not in ("", ".", "..") and part.isprintable() and not core._device(part)
               and not any(c in part for c in '<>:"|?*') and not part.endswith((" ", "."))
               and not re.search(r"~\d+(?:\.|$)", part) for part in name.split("/"))


def _allowed(name):
    if not _safe_rel(name):
        return False
    parts = name.split("/")
    if parts[0] == "bin" and len(parts) == 2:
        return payload.host_name(parts[1])
    if len(parts) >= 4 and parts[:2] == ["managed", "versions"] and core.version(parts[2]):
        leaf = "/".join(parts[3:])
        return leaf == core.MANIFEST or core._plain_path(leaf)
    if len(parts) >= 3 and parts[0] == "runtimes" and core.sha(parts[1]):
        return (parts[2:] == ["runtime-manifest.json"] or
                len(parts) >= 4 and parts[2] == "runtime" and win._file_allowed("/".join(parts[3:])))
    return False


def _dir_allowed(name):
    parts = name.split("/")
    return (_safe_rel(name) and (name in {"bin", "managed", "managed/versions", "runtimes"}
            or len(parts) >= 3 and parts[:2] == ["managed", "versions"] and core.version(parts[2])
            and parts[3:] in ([], ["src"], ["src", "engraving"])
            or len(parts) >= 2 and parts[0] == "runtimes" and core.sha(parts[1])
            and (len(parts) == 2 or parts[2] == "runtime")))


def _state(raw, root):
    s = core._read_json(raw)
    need(type(s) is dict and set(s) == {"schema", "identity", "root", "workspace", "active", "phase",
                                       "host_sha", "versions", "files", "dirs", "shortcut", "lease"}
         and type(s["schema"]) is int and s["schema"] == 1
         and type(s["identity"]) is str and re.fullmatch(r"[0-9a-f]{32}", s["identity"])
         and _id(s["root"]) and tuple(s["root"]) == root.key
         and type(s["workspace"]) is str and len(s["workspace"]) < 32768
         and s["phase"] in ("installed", "uninstalling")
         and core.sha(s["host_sha"]) and type(s["versions"]) is dict
         and 0 < len(s["versions"]) <= MAX_VERSIONS
         and type(s["active"]) is str and s["active"] in s["versions"] and _id(s["lease"]), "INVALID_INSTALL_STATE", "安装登记不符。")
    for version, entry in s["versions"].items():
        need(core.version(version) and type(entry) is dict and set(entry) == {"package_sha256", "manifest_sha256",
             "runtime_sha", "lock_sha", "commit", "tree"}
             and all(core.sha(entry[k]) for k in ("package_sha256", "manifest_sha256", "runtime_sha", "lock_sha"))
             and all(type(entry[k]) is str and payload.SHA.fullmatch(entry[k]) for k in ("commit", "tree")),
             "INVALID_INSTALL_STATE", "版本绑定无效。")
    files, dirs = s["files"], s["dirs"]
    need(type(files) is list and len(files) <= MAX_ROWS and type(dirs) is list and len(dirs) <= MAX_ROWS,
         "INVALID_INSTALL_STATE", "安装清单超限。")
    need(all(type(row) is dict and set(row) == {"path", "bytes", "sha256", "key"}
             and _allowed(row["path"]) and core.sha(row["sha256"]) and _id(row["key"])
             and type(row["bytes"]) is int and 0 <= row["bytes"] <= win.MAX_FILE for row in files)
         and all(type(row) is dict and set(row) == {"path", "key"} and _dir_allowed(row["path"])
                 and _id(row["key"]) for row in dirs),
         "INVALID_INSTALL_STATE", "安装清单文件或目录身份不符。")
    paths = [r["path"].casefold() for r in files + dirs]
    dirpaths = {r["path"] for r in dirs}
    parents = {p.as_posix() for row in files + dirs for p in PurePosixPath(row["path"]).parents if p != PurePosixPath(".")}
    need(len(set(paths)) == len(paths) and parents <= dirpaths,
         "INVALID_INSTALL_STATE", "安装清单路径冲突或父目录缺失。")
    sc = s["shortcut"]
    need(sc is None or type(sc) is dict and set(sc) == {"path", "bytes", "sha256", "key"}
         and type(sc["path"]) is str and len(sc["path"]) < 32768 and _id(sc["key"])
         and type(sc["bytes"]) is int and 0 < sc["bytes"] <= 1024**2 and core.sha(sc["sha256"]),
         "INVALID_INSTALL_STATE", "桌面快捷方式登记无效。")
    return s


def _file_info(path, root):
    count, digest, key = payload.hash_file(path, win.MAX_FILE)
    return {"path": path.relative_to(root.path).as_posix(), "bytes": count, "sha256": digest, "key": list(key)}


def _new_rows(owned, root):
    files, dirs = [], []
    for path, (key, is_dir) in owned.items.items():
        if is_dir:
            need(core._directory(path) == key, "INSTALL_CHANGED", "安装目录已变化。")
            dirs.append({"path": path.relative_to(root.path).as_posix(), "key": list(key)})
        elif path.name != LEASE:
            row = _file_info(path, root)
            need(row["key"] == list(key), "INSTALL_CHANGED", "安装文件身份已变化。")
            files.append(row)
    return files, dirs


def _dir_rows(state):
    return {row["path"]: tuple(row["key"]) for row in state["dirs"]}


def _check_parents(root, name, directories):
    root.check()
    for parent in PurePosixPath(name).parents:
        if parent == PurePosixPath("."):
            break
        need(directories.get(parent.as_posix()) == core._directory(root.path / parent),
             "INSTALL_CHANGED", "安装目录身份已改变。")


def _verify_dirs(root, dirs, selected):
    root.check()
    for name in sorted(selected, key=lambda n: (n.count("/"), n)):
        info = (root.path / name).lstat()
        need(core._regular(info, directory=True) and core._identity(info) == dirs[name],
             "INSTALL_CHANGED", "原安装目录身份已改变。")


def _verify_rows(root, state, *, wanted=None):
    dirs = _dir_rows(state)
    selected_files = [row for row in state["files"] if wanted is None or wanted(row["path"])]
    selected_dirs = {name for name in dirs if wanted is None or wanted(name)}
    for row in selected_files:
        for parent in PurePosixPath(row["path"]).parents:
            if parent == PurePosixPath("."):
                break
            name = parent.as_posix()
            need(name in dirs, "INSTALL_CHANGED", "安装目录身份已改变。")
            selected_dirs.add(name)
    for name in tuple(selected_dirs):
        for parent in PurePosixPath(name).parents:
            if parent == PurePosixPath("."):
                break
            pname = parent.as_posix()
            need(pname in dirs, "INSTALL_CHANGED", "安装目录身份已改变。")
            selected_dirs.add(pname)
    _verify_dirs(root, dirs, selected_dirs)
    if wanted is None or wanted("bin"):
        expected_host = {row["path"].split("/", 1)[1] for row in state["files"] if row["path"].startswith("bin/")}
        need({p.name for p in (root.path / "bin").iterdir()} == expected_host,
             "HOST_INVENTORY", "安装管理目录有缺失或额外文件。")
    for row in selected_files:
        payload.validate_file(root.path / row["path"], row, identity=row["key"])
    _verify_dirs(root, dirs, selected_dirs)


def _bound(root, workspace, state, version, *, hooks=None):
    _check_data_roots(root.path, workspace.path, hooks)
    r = state["versions"][version]
    rt_root = f"runtimes/{r['runtime_sha']}"
    rt_prefix = rt_root + "/runtime/"
    _verify_rows(root, state, wanted=lambda n: n == "bin" or n.startswith("bin/")
                 or n == "managed" or n == "managed/versions"
                 or n == f"managed/versions/{version}" or n.startswith(f"managed/versions/{version}/")
                 or n == "runtimes" or n == rt_root or n == rt_root + "/runtime-manifest.json")
    dirs = _dir_rows(state)
    rt_dirs = {name for name in dirs
               if name == "runtimes" or name == rt_root or name == rt_root + "/runtime"
               or name.startswith(rt_prefix)}
    _verify_dirs(root, dirs, rt_dirs)
    source_root = core.Directory.capture(root.path / "managed" / "versions")
    core.InstallRoot._verify_version(source_root, version, r)
    source = source_root.path / version
    lock, _ = core._read(source / "requirements.lock", core.MAX_FILE)
    need(core.digest(lock) == r["lock_sha"], "RUNTIME_LOCK_MISMATCH", "已登记版本依赖锁不符。")
    rt = root.path / "runtimes" / r["runtime_sha"]
    proof = win.verify_runtime(rt / "runtime", rt / "runtime-manifest.json", r["runtime_sha"], lock,
                               disjoint=(root.path / "managed", workspace.path), _owned_area=root)
    ledger_rt = {
        row["path"][len(rt_prefix):]: (row["bytes"], row["sha256"], tuple(row["key"]))
        for row in state["files"] if row["path"].startswith(rt_prefix)
    }
    need(ledger_rt.keys() == proof.files.keys()
         and all(ledger_rt[name] == (proof.files[name][0], proof.files[name][1], proof.stamps[name][0])
                 for name in proof.files),
         "INSTALL_CHANGED", "运行环境文件身份或内容与安装登记清单不符。")
    _verify_dirs(root, dirs, rt_dirs)
    return source, proof


class WindowsHooks:
    """OS operations are explicit and isolated for synthetic local tests."""
    def system(self, target):
        need(os.name == "nt", "WINDOWS_REQUIRED", "A119 仅支持原生 Windows 11 x64。")
        version = sys.getwindowsversion()
        need(version.platform_version >= (10, 0, 22000) and version.product_type == 1,
             "WINDOWS_REQUIRED", "本安装程序仅面向 Windows 11 x64 工作站，旧系统待独立评估。")
        native = ctypes.c_ushort()
        process = ctypes.c_ushort()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        token = ctypes.c_void_p()
        advapi.OpenProcessToken.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))
        advapi.GetTokenInformation.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                               ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        need(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)),
             "INSTALL_PERMISSION", "无法确认当前普通用户权限。")
        try:
            elevation, size = ctypes.c_ulong(), ctypes.c_ulong()
            need(advapi.GetTokenInformation(token, 20, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size))
                 and elevation.value == 0, "INSTALL_PERMISSION", "请以普通用户安装，不要使用管理员。")
        finally:
            kernel.CloseHandle(token)
        for fn_name in ("GetWindowsDirectoryW", "GetSystemDirectoryW"):
            buffer = ctypes.create_unicode_buffer(32768)
            count = getattr(kernel, fn_name)(buffer, len(buffer))
            need(0 < count < len(buffer) and core._separate(target, Path(buffer.value)),
                 "UNSAFE_INSTALL_ROOT", "不允许接管系统目录。")
        fn = kernel.IsWow64Process2
        fn.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort))
        fn.restype = ctypes.c_int
        need(fn(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native))
             and native.value == 0x8664 and process.value in (0, 0x8664)
             and version.platform_version >= (10, 0, 22000) and version.product_type == 1,
             "WINDOWS_REQUIRED", "需要原生 Windows 11 x64 工作站，不支持模拟或其他平台。")
        need(kernel.GetDriveTypeW(ctypes.c_wchar_p(target.anchor)) == 3,
             "UNSAFE_INSTALL_ROOT", "请选择固定本地卷上的独立目录。")
        fs = ctypes.create_unicode_buffer(32)
        need(kernel.GetVolumeInformationW(ctypes.c_wchar_p(target.anchor), None, 0, None, None, None, fs, len(fs))
             and fs.value.upper() == "NTFS", "UNSAFE_INSTALL_ROOT", "本版只在普通 NTFS 本地卷安装。")
        for key in ("WINDIR", "SYSTEMROOT", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            value = os.environ.get(key)
            if value:
                protected = Path(value)
                need(core._separate(target, protected), "UNSAFE_INSTALL_ROOT", "不允许安装到系统或共用程序目录。")
        for key in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            value = os.environ.get(key)
            if value:
                protected = Path(value)
                need(not protected.is_relative_to(target), "UNSAFE_INSTALL_ROOT", "不能接管用户或临时数据根。")
        # Explicit root creation still needs ordinary parent/real identity guards.

    def reg(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY, 0, winreg.KEY_READ) as k:
                result = {}
                for index in range(winreg.QueryInfoKey(k)[1]):
                    name, value, kind = winreg.EnumValue(k, index)
                    result[name] = (value, kind)
                need(winreg.QueryInfoKey(k)[0] == 0, "REGISTRY_CONFLICT", "卸载登记存在未知子项。")
                return result
        except FileNotFoundError:
            return None

    def register(self, expected, after):
        import winreg
        need(self.reg() == expected, "REGISTRY_CONFLICT", "本应用卸载登记已改变。")
        if after is None:
            if expected is not None:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGKEY)
            return
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGKEY, 0, winreg.KEY_SET_VALUE) as key:
            for name, (value, kind) in after.items():
                winreg.SetValueEx(key, name, 0, kind, value)
            for name in (expected or {}):
                if name not in after:
                    winreg.DeleteValue(key, name)
        need(self.reg() == after, "REGISTRY_IO", "不能核实卸载登记。")

    def _known_folder(self, folder_id):
        from ctypes import wintypes
        class GUID(ctypes.Structure):
            _fields_ = [("data1", wintypes.DWORD), ("data2", wintypes.WORD), ("data3", wintypes.WORD),
                        ("data4", ctypes.c_ubyte * 8)]
        import uuid
        guid = GUID.from_buffer_copy(uuid.UUID(folder_id).bytes_le)
        location = ctypes.c_void_p()
        shell = ctypes.WinDLL("shell32")
        ole = ctypes.WinDLL("ole32")
        shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                              ctypes.POINTER(ctypes.c_void_p)]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        need(shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(location)) == 0,
             "USER_FOLDER_UNKNOWN", "无法核实当前用户数据目录。")
        try:
            return core.Directory.capture(ctypes.wstring_at(location)).path
        finally:
            ole.CoTaskMemFree(location)

    def desktop(self):
        return self._known_folder("B4BFCC3A-DB2C-424C-B029-7FE99A87C641") / "精雕 AI 工作台.lnk"

    def data_roots(self):
        if os.name != "nt":
            return ()
        # Qt desktop main sets ApplicationName("Engraving Workbench") with
        # AppLocalDataLocation; A116 recovery is a subdirectory of that root.
        # Preserve its current location and conservatively reserve roaming
        # per-app data as well. Do not change or create these directories here.
        return tuple(self._known_folder(guid) / "Engraving Workbench" for guid in (
            "F1B32785-6FBA-4FCF-9D55-7B8E7F157091",  # LocalAppData
            "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D",  # RoamingAppData
        ))

    def shortcut(self, native, target, workspace, output):
        result = subprocess.run([str(native), "--make-shortcut", str(target), str(workspace), str(output)],
                                cwd=native.parent, shell=False, check=False,
                                env=win._launch_env(core.Directory.capture(native.parent), os.environ))
        need(result.returncode == 0, "SHORTCUT_IO", "创建桌面快捷方式失败。")

    def delete_file(self, path, row, *, preflight=False):
        from ctypes import wintypes
        import msvcrt
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get = kernel.CreateFileW
        get.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        get.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.SetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                                        ctypes.c_void_p, wintypes.DWORD)
        kernel.SetFileInformationByHandle.restype = wintypes.BOOL
        handle = get(str(path), 0x80000000 | 0x10000, 1, None, 3, 0x00200000, None)
        need(handle not in (None, ctypes.c_void_p(-1).value), "INSTALL_BUSY", "登记文件被占用或不可删除。")
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel.CloseHandle(handle)
            raise
        with os.fdopen(fd, "rb") as stream:
            visible, opened = path.lstat(), os.fstat(stream.fileno())
            need(core._regular(opened) and core._regular(visible)
                 and core._identity(opened) == tuple(row["key"]) == core._identity(visible)
                 and opened.st_size == row["bytes"], "RESOURCE_CHANGED", "删除前登记文件身份已改变。")
            digest = sha256()
            total = 0
            while block := stream.read(payload.CHUNK):
                digest.update(block)
                total += len(block)
                need(total <= row["bytes"], "RESOURCE_CHANGED", "登记文件长度改变。")
            need(total == row["bytes"] and digest.hexdigest() == row["sha256"],
                 "RESOURCE_CHANGED", "删除前登记文件实际字节已改变。")
            if not preflight:
                disposition = ctypes.c_ubyte(1)
                need(kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)),
                     "INSTALL_BUSY", "不能删除该已核验文件。")

    def message(self, text):
        ctypes.windll.user32.MessageBoxW(None, text, APP, 0x40)


def _registry(root, state):
    # REG_SZ = 1 / REG_DWORD = 4; no global PATH, system or Codex writes.
    version = state["active"]
    return {"DisplayName": (APP, 1), "DisplayVersion": (version, 1), "Publisher": ("Engraving Workbench", 1),
            "InstallLocation": (str(root.path), 1), "A119Identity": (state["identity"], 1),
            "DisplayIcon": (str(root.path / "bin" / "EngravingWorkbench.exe"), 1),
            "UninstallString": ('"' + str(root.path / "bin" / "Uninstall.exe") + '"', 1),
            "NoModify": (1, 4), "NoRepair": (1, 4)}


def _check_data_roots(program, project, hooks=None):
    """Reject overlap without creating or moving configuration/recovery data."""
    hooks = hooks if hooks is not None else WindowsHooks()
    roots = hooks.data_roots() if hasattr(hooks, "data_roots") else ()
    for data in roots:
        base = core._literal(data)
        for path in (program, project):
            need(not any(re.search(r"~[0-9]+(?:\.|$)", part) for part in path.parts)
                 and core._separate(path, base), "USER_DATA_CONFLICT",
                 "程序、工程及本机配置/恢复记录必须独立，不能使用重叠或别名路径。")
            if _present(base):
                known = core.Directory.capture(base)
                if _present(path):
                    need(core._independent(known, core.Directory.capture(path)), "USER_DATA_CONFLICT",
                         "程序或工程实际目录与用户配置/恢复记录重叠。")
                else:
                    need(known.key not in core._directory_keys(path.parent), "USER_DATA_CONFLICT",
                         "新目录的实际父目录与用户配置/恢复记录重叠。")


def _root(root_path, workspace, hooks, *, source=None):
    path = core._literal(root_path)
    hooks.system(path)
    parent = core.Directory.capture(path.parent)
    project = core.Directory.capture(workspace)
    need(core._separate(path, project.path) and project.key not in core._directory_keys(parent.path),
         "UNSAFE_INSTALL_ROOT", "安装位置和工程目录必须独立。")
    _check_data_roots(path, project.path, hooks)
    if source is not None:
        need(core._separate(path, source.path), "UNSAFE_INSTALL_ROOT", "不能安装到安装资源目录或其祖先。")
    new = not _present(path)
    if new:
        parent.check()
        path.mkdir(mode=0o700)
    root = core.Directory.capture(path)
    need(core._independent(root, project), "UNSAFE_INSTALL_ROOT", "安装位置和工程目录互相包含。")
    return root, project, new


def _entry_state(root):
    raw, stamp = core._read(root.path / STATE, MAX_STATE)
    return _state(raw, root), raw, stamp


def _record(root, state, previous):
    raw = core._json(state)
    need(len(raw) <= MAX_STATE, "INSTALL_LIMIT", "安装登记超出上限。")
    _state(raw, root)

    def verify():
        root.check()
        if previous is None:
            need(not _present(root.path / STATE), "INSTALL_CHANGED", "安装状态已出现。")
        else:
            need(core._read(root.path / STATE, MAX_STATE) == previous, "INSTALL_CHANGED", "安装状态已变化。")
    core._atomic(root.path / STATE, raw, verify, replace=previous is not None)


def _shortcut_record(hooks, root, workspace, old, requested, owned_external):
    prior = old["shortcut"] if old else None
    if prior is not None:
        target = hooks.desktop()
        need(Path(prior["path"]) == target, "SHORTCUT_CHANGED", "桌面快捷方式位置发生变化。")
        payload.validate_file(target, prior, identity=prior["key"])
        return prior  # Upgrade never deletes or silently moves the existing choice.
    if not requested:
        return None
    target = hooks.desktop()
    need(not _present(target), "SHORTCUT_CONFLICT", "桌面存在同名未知快捷方式。")
    parent = core.Directory.capture(target.parent)
    temp = parent.path / (".engraving-" + uuid4().hex + ".lnk")
    try:
        hooks.shortcut(root.path / "bin" / "EngravingWorkbench.exe",
                       root.path / "bin" / "EngravingWorkbench.exe", workspace.path, temp)
        count, digest, key = payload.hash_file(temp, 1024**2)
        parent.check()
        need(not _present(target) and core._identity(temp.lstat()) == key,
             "SHORTCUT_CONFLICT", "桌面目标已改变。")
        # Windows rename is atomic no-replace; tests use a separate fake adapter.
        if os.name == "nt":
            os.rename(temp, target)
        else:
            os.link(temp, target, follow_symlinks=False)
            temp.unlink()
        owned_external.append((target, key))
        row = {"path": str(target), "bytes": count, "sha256": digest, "key": list(key)}
        payload.validate_file(target, row, identity=key)
        return row
    finally:
        if _present(temp):
            try:
                # Only remove the unique temp that we have actually hashed.
                if "key" in locals():
                    core._remove_owned(temp, key)
            except (OSError, core.CandidateError):
                pass


def install(bundle, root_path, workspace, desktop, *, hooks=None, confirmed=False):
    need(confirmed is True and type(desktop) is bool, "CONFIRMATION_REQUIRED", "尚未明确确认安装。")
    hooks = hooks or WindowsHooks()
    # Reconcile system and user choices before creating program files.
    hooks.system(core._literal(root_path))
    desired = sum(size for size, digest in bundle.runtime_files.values()) + sum(r["bytes"] for r in bundle.hosts.values())
    desired += bundle.files["candidate.zip"]["bytes"] + 64 * 1024**2
    need(shutil.disk_usage(core._literal(root_path).parent).free >= desired,
         "DISK_SPACE", "所选安装盘空间不足。")
    root, project, root_created = _root(root_path, workspace, hooks, source=bundle.source)
    owned = payload.Owned(root)
    created_runtime = None
    changed_reg = None
    external = []
    installed = False
    lease_path = root.path / LEASE
    try:
        if _present(root.path / STATE):
            need(_present(lease_path), "INSTALL_CHANGED", "安装租约缺失。")
        else:
            need(not list(root.path.iterdir()), "INSTALL_ROOT_NOT_EMPTY", "不能接管非空未登记目录。")
            owned.write(lease_path, b"A119 lease\n")
        expected_lease = _entry_state(root)[0]["lease"] if _present(root.path / STATE) else core._identity(lease_path.lstat())
        with locks.lease(lease_path, exclusive=True, expected=expected_lease):
            old, prior = None, None
            if _present(root.path / STATE):
                old, raw, stamp = _entry_state(root)
                prior = (raw, stamp)
                need(old["phase"] == "installed", "UNINSTALL_IN_PROGRESS", "先完成当前卸载，不可接管。")
                _verify_rows(root, old)
                owned.trusted = {root.path / name: key for name, key in _dir_rows(old).items()}
                need(tuple(old["lease"]) == tuple(expected_lease), "INSTALL_CHANGED", "安装租约身份不符。")
                need(old["host_sha"] == bundle.host_sha, "HOST_VERSION_CONFLICT",
                     "管理入口版本不同；须由本地评审明确迁移，保留原版。")
                need(old["workspace"] == str(project.path), "WORKSPACE_MISMATCH",
                     "升级不得改写已登记默认工程目录。")
            old_reg = hooks.reg()
            need(old_reg == (_registry(root, old) if old else None), "REGISTRY_CONFLICT", "已有未知或不符的卸载登记。")
            data = bundle.data
            record = {"package_sha256": bundle.candidate.archive_hash,
                      "manifest_sha256": core.digest(bundle.candidate.manifest_raw),
                      "runtime_sha": bundle.runtime_sha, "lock_sha": core.digest(bundle.candidate.payload["requirements.lock"]),
                      "commit": data["commit"], "tree": data["tree"]}
            version = bundle.version
            known = old["versions"].get(version) if old else None
            need(known is None or known == record, "VERSION_CONFLICT", "同版本源码或运行时不同，不覆盖。")
            need(old is None or core.version_key(version) >= core.version_key(old["active"]),
                 "DOWNGRADE_REQUIRES_ROLLBACK", "不能隐式降级。")
            need(old is None or known is not None or len(old["versions"]) < MAX_VERSIONS,
                 "INSTALL_LIMIT", "已登记版本超限，不自动删旧版。")
            if old is None:
                for rel in ("bin", "managed", "managed/versions", "runtimes"):
                    owned.mkdir(root.path / rel)
                for name, row in bundle.hosts.items():
                    owned.copy(bundle.source.path / "bootstrap" / name, root.path / "bin" / name, row)
            if not known:
                source = root.path / "managed" / "versions" / version
                owned.mkdir(source)
                owned.mkdir(source / "src")
                owned.mkdir(source / "src" / "engraving")
                for name, content in {core.MANIFEST: bundle.candidate.manifest_raw, **bundle.candidate.payload}.items():
                    owned.write(source / name, content)
                core.InstallRoot._verify_version(core.Directory.capture(source.parent), version, record)
            rt = root.path / "runtimes" / bundle.runtime_sha
            if not _present(rt):
                owned.mkdir(rt)
                created_runtime = payload.Owned(core.Directory.capture(rt))
                payload.extract_runtime(bundle, rt, created_runtime)
            elif old is None or not any(r["runtime_sha"] == bundle.runtime_sha for r in old["versions"].values()):
                need(False, "RUNTIME_CONFLICT", "存在未登记运行时目录，不接管。")
            proof = win.verify_runtime(rt / "runtime", rt / "runtime-manifest.json", bundle.runtime_sha,
                                       bundle.candidate.payload["requirements.lock"],
                                       disjoint=(root.path / "managed", project.path), _owned_area=root)
            files, dirs = _new_rows(owned, root)
            if created_runtime is not None:
                rfiles, rdirs = _new_rows(created_runtime, root)
                files.extend(rfiles)
                dirs.extend(rdirs)
            state = {"schema": 1, "identity": old["identity"] if old else uuid4().hex,
                     "root": list(root.key), "workspace": str(project.path), "active": version, "phase": "installed",
                     "lease": list(expected_lease),
                     "host_sha": bundle.host_sha, "versions": (old["versions"] if old else {}) | {version: record},
                     "files": (old["files"] if old else []) + files, "dirs": (old["dirs"] if old else []) + dirs,
                     "shortcut": _shortcut_record(hooks, root, project, old, desktop, external)}
            _verify_rows(root, state)
            proof.check()
            project.check()
            # Own registry change only; rollback on a confirmed failed activation.
            new_reg = _registry(root, state)
            changed_reg = (old_reg, new_reg)
            hooks.register(old_reg, new_reg)
            _record(root, state, prior)
            installed = True
            return {"status": "installed", "version": version, "workspace_preserved": True}
    except (OSError, core.CandidateError, locks.LeaseError, ValueError):
        if not installed:
            try:
                # Registry may be partially written: don't remove foreign data or guess.
                if changed_reg is not None:
                    previous, expected = changed_reg
                    observed = hooks.reg()
                    if observed == expected:
                        hooks.register(expected, previous)
                    elif observed != previous:
                        # Only values from this transaction or its exact predecessor are safe to restore.
                        allowed = {k: {v, (previous or {}).get(k)} for k, v in expected.items()}
                        if observed is not None and all(k in allowed and v in allowed[k] for k, v in observed.items()):
                            hooks.register(observed, previous)
            except (OSError, core.CandidateError):
                pass
            for path, identity in external:
                core._remove_owned(path, identity)
            if created_runtime is not None:
                created_runtime.cleanup()
            owned.cleanup()
            if root_created:
                core._remove_owned(root.path, root.key, directory=True)
        raise


CHILD_CODE = r"""import hashlib, importlib.util, os, sys
from pathlib import Path
import json
lease_path, lease_module, state_path, expected, app, deps, work, module, version, build = sys.argv[1:]
spec = importlib.util.spec_from_file_location("installed_lease", lease_module)
lease = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lease)
def read_state():
    with Path(state_path).open("rb") as stream:
        data = stream.read(32 * 1024**2 + 1)
    if len(data) > 32 * 1024**2:
        raise SystemExit("Installed state exceeds the bounded ledger size.")
    return data
initial = read_state()
if hashlib.sha256(initial).hexdigest() != expected:
    raise SystemExit("Installed version changed before startup.")
with lease.lease(lease_path, expected=json.loads(initial)["lease"]):
    if hashlib.sha256(read_state()).hexdigest() != expected:
        raise SystemExit("Installed version changed before startup.")
    from runpy import run_module
    package = Path(app) / "engraving"
    src = importlib.util.spec_from_file_location("engraving", package / "__init__.py",
                                                submodule_search_locations=[str(package)])
    application = importlib.util.module_from_spec(src)
    sys.path.append(deps)
    wheel_root = Path(deps)
    if (wheel_root / "pywin32.pth").is_file():
        sys.path.extend(str(wheel_root / f) for f in ("win32", "win32/lib", "pythonwin"))
        dlls = os.add_dll_directory(wheel_root / "pywin32_system32")
    sys.modules["engraving"] = application
    src.loader.exec_module(application)
    if module not in ("engraving.desktop", "engraving.mcp_bridge"):
        raise SystemExit("Unknown installed entry.")
    sys.argv = [module, "--workspace", work]
    os.environ["ENGRAVING_INSTALLED_BUILD"] = build
    if module == "engraving.desktop":
        os.environ["ENGRAVING_INSTALLED_VERSION"] = version
    run_module(module, run_name="__main__", alter_sys=True)
"""


def installed_root(supplied):
    return core.Directory.capture(supplied)


def launch(root_path, mode, workspace=None, *, spawn=subprocess.Popen):
    need(mode in ("desktop", "mcp"), "INVALID_ENTRY", "未知安装入口。")
    root = installed_root(root_path)
    expected = _entry_state(root)[0]["lease"]
    with locks.lease(root.path / LEASE, expected=expected):
        state, raw, stamp = _entry_state(root)
        need(state["lease"] == expected, "INSTALL_CHANGED", "安装租约身份不符。")
        need(state["phase"] == "installed", "UNINSTALL_IN_PROGRESS", "本应用正在卸载。")
        project = core.Directory.capture(workspace if workspace else state["workspace"])
        need(mode != "mcp" or workspace is not None, "WORKSPACE_REQUIRED", "MCP 必须明确工程目录。")
        need(core._independent(root, project), "UNSAFE_WORKSPACE", "工程目录必须与安装位置独立。")
        version = state["active"]
        source, proof = _bound(root, project, state, version)
        root.check()
        project.check()
        need(core._read(root.path / STATE, MAX_STATE) == (raw, stamp), "INSTALL_CHANGED", "活动安装版本已改变。")
        module = "engraving.desktop" if mode == "desktop" else "engraving.mcp_bridge"
        binding = state["versions"][version]
        build_key = sha256((binding["manifest_sha256"] + ":" + binding["runtime_sha"]).encode("ascii")).hexdigest()
        argv = [str(proof.directory.path / "python.exe"), "-I", "-S", "-B", "-X", "utf8", "-c", CHILD_CODE,
                str(root.path / LEASE), str(root.path / "bin" / "a119_lease.py"), str(root.path / STATE),
                core.digest(raw), str(source / "src"), str(proof.directory.path / win.SITE),
                str(project.path), module, version, build_key]
        # Child also acquires a shared lease itself after checking our exact
        # state digest, so a lost parent cannot leave a running app unprotected.
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        if mode == "mcp":
            # On Windows, CREATE_NO_WINDOW without STARTF_USESTDHANDLES drops
            # redirected stdio pipes; explicitly forward the standard streams.
            options.update(stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
        process = spawn(argv, cwd=source, env=win._launch_env(proof.directory, os.environ), shell=False, **options)
        return process.wait()


def configuration(root_path, workspace):
    root = installed_root(root_path)
    expected = _entry_state(root)[0]["lease"]
    with locks.lease(root.path / LEASE, expected=expected):
        state, raw, stamp = _entry_state(root)
        project = core.Directory.capture(workspace)
        need(state["phase"] == "installed" and state["lease"] == expected and core._independent(root, project),
             "WORKSPACE_MISMATCH", "需要同一安装的独立工作区。")
        _bound(root, project, state, state["active"])
        # This is a requested local configuration example, not diagnostic text
        # or a change to the user's actual Codex configuration.
        return ("[mcp_servers.engraving]\ncommand = " + json.dumps(str(root.path / "bin" / "EngravingMCP.exe"), ensure_ascii=False)
                + "\nargs = [\"--workspace\", " + json.dumps(str(project.path), ensure_ascii=False) + "]")


def rollback(root_path, selected, *, confirmed=False, hooks=None):
    need(confirmed is True and core.version(selected), "CONFIRMATION_REQUIRED", "明确选择已登记的回滚版本。")
    hooks = hooks or WindowsHooks()
    root = installed_root(root_path)
    expected = _entry_state(root)[0]["lease"]
    with locks.lease(root.path / LEASE, exclusive=True, expected=expected):
        state, raw, stamp = _entry_state(root)
        need(state["lease"] == expected, "INSTALL_CHANGED", "安装租约身份不符。")
        need(state["phase"] == "installed" and selected in state["versions"], "UNKNOWN_VERSION", "没有该已登记版本。")
        workspace = core.Directory.capture(state["workspace"])
        source, proof = _bound(root, workspace, state, selected, hooks=hooks)
        root.check()
        before = _registry(root, state)
        after_state = state | {"active": selected}
        after = _registry(root, after_state)
        try:
            hooks.register(before, after)
            _record(root, after_state, (raw, stamp))
        except (OSError, core.CandidateError):
            observed = hooks.reg()
            if observed == after:
                hooks.register(after, before)
            elif observed is not None and all(k in before and v in (before[k], after[k]) for k, v in observed.items()):
                hooks.register(observed, before)
            raise
        return {"status": "rolled_back", "version": selected, "workspace_preserved": True}


def uninstall(root_path, *, confirmed=False, hooks=None):
    """Actual managed-file removal. Called by a worker outside product root."""
    need(confirmed is True, "CONFIRMATION_REQUIRED", "尚未明确确认卸载。")
    hooks = hooks or WindowsHooks()
    root = installed_root(root_path)
    need(not Path(__file__).absolute().is_relative_to(root.path), "UNINSTALL_WORKER_REQUIRED",
         "完整卸载需使用独立的临时管理进程。")
    lease_path = root.path / LEASE
    key = core._identity(lease_path.lstat())
    expected = _entry_state(root)[0]["lease"]
    with locks.lease(lease_path, exclusive=True, expected=expected):
        state, raw, stamp = _entry_state(root)
        need(state["lease"] == expected, "INSTALL_CHANGED", "安装租约身份不符。")
        expected_reg = _registry(root, state)
        need(hooks.reg() == expected_reg, "REGISTRY_CONFLICT", "卸载登记不符，不删除其他应用记录。")
        directories = _dir_rows(state)
        # Refuse modified owned files before deleting anything. Missing files
        # during an interrupted prior uninstall count only after phase persisted.
        remaining = []
        for row in state["files"]:
            path = root.path / row["path"]
            if not _present(path):
                need(state["phase"] == "uninstalling", "INSTALL_CHANGED", "登记文件缺失；先核对安装状态。")
                continue
            _check_parents(root, row["path"], directories)
            payload.validate_file(path, row, identity=row["key"])
            hooks.delete_file(path, row, preflight=True)
            remaining.append(row)
        shortcut = state["shortcut"]
        if shortcut:
            path = hooks.desktop()
            need(path == Path(shortcut["path"]), "SHORTCUT_CHANGED", "原快捷方式路径不符。")
            if _present(path):
                payload.validate_file(path, shortcut, identity=shortcut["key"])
                hooks.delete_file(path, shortcut, preflight=True)
            else:
                need(state["phase"] == "uninstalling", "SHORTCUT_CHANGED", "登记快捷方式已缺失。")
        if state["phase"] == "installed":
            _record(root, state | {"phase": "uninstalling"}, (raw, stamp))
            state, raw, stamp = _entry_state(root)
        # Delete exact contents, with host assets last; retain state/ARP on failure.
        for row in sorted(remaining, key=lambda r: (r["path"].startswith("bin/"), r["path"])):
            path = root.path / row["path"]
            _check_parents(root, row["path"], directories)
            hooks.delete_file(path, row)
        if shortcut and _present(Path(shortcut["path"])):
            path = hooks.desktop()
            hooks.delete_file(path, shortcut)
        for name in sorted(directories, key=lambda n: (-n.count("/"), n)):
            path = root.path / name
            if _present(path):
                # Only remove the exact empty directory; preserve unknown children.
                _check_parents(root, name, directories)
                if core._directory(path) == directories[name]:
                    core._remove_owned(path, directories[name], directory=True)
        need(core._read(root.path / STATE, MAX_STATE) == (raw, stamp), "INSTALL_CHANGED", "卸载状态改变。")
        hooks.register(expected_reg, None)
        (root.path / STATE).unlink()
    core._remove_owned(lease_path, key)
    retained = bool(list(root.path.iterdir()))
    core._remove_owned(root.path, root.key, directory=True)
    return {"status": "uninstalled", "unknown_files_preserved": retained, "workspace_preserved": True}


def _prepare_worker(root_path, launcher_pid):
    """Copy only our verified host to a temporary location. Hand over exact wait handles."""
    root = installed_root(root_path)
    expected = _entry_state(root)[0]["lease"]
    with locks.lease(root.path / LEASE, exclusive=True, expected=expected):
        state, _, _ = _entry_state(root)
        need(state["lease"] == expected, "INSTALL_CHANGED", "安装租约身份不符。")
        _verify_rows(root, state, wanted=lambda n: n == "bin" or n.startswith("bin/"))
        temp = Path(tempfile.mkdtemp(prefix="Engraving-A119-uninstall-")).absolute()
        temporary = core.Directory.capture(temp)
        owned = payload.Owned(temporary)
        host = [r for r in state["files"] if r["path"].startswith("bin/")]
        for row in host:
            dst = temp / Path(row["path"]).name
            owned.copy(root.path / row["path"], dst, row)
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handles = [kernel.OpenProcess(0x00100000, True, pid) for pid in (launcher_pid, os.getpid())]
        try:
            need(all(handles), "UNINSTALL_WORKER_REQUIRED", "无法核实退出中的安装管理进程。")
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {"handle_list": handles}
            argv = [str(temp / "python.exe"), "-I", "-S", "-B", "-X", "utf8", str(temp / "a119_candidate.py"),
                    "uninstall-worker", "--root", str(root.path), "--wait", *(str(int(h)) for h in handles)]
            subprocess.Popen(argv, cwd=temp, close_fds=True, startupinfo=startup, shell=False,
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             env=win._launch_env(temporary, os.environ))
        finally:
            for h in handles:
                if h:
                    kernel.CloseHandle(h)


def _wait(handles):
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    for value in handles:
        try:
            need(kernel.WaitForSingleObject(value, 120_000) == 0, "INSTALL_BUSY", "原管理进程尚未退出，不继续卸载。")
        finally:
            kernel.CloseHandle(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description="A119 installed workbench")
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("install")
    for key in ("bundle", "sha256", "root", "workspace"):
        s.add_argument("--" + key, required=True)
    s.add_argument("--desktop-shortcut", choices=("yes", "no"), required=True)
    s.add_argument("--confirmed", action="store_true")
    for mode in ("desktop", "mcp"):
        p = sub.add_parser(mode)
        p.add_argument("--root", required=True)
        p.add_argument("--workspace", required=mode == "mcp")
    p = sub.add_parser("mcp-config")
    p.add_argument("--root", required=True)
    p.add_argument("--workspace", required=True)
    p = sub.add_parser("rollback")
    p.add_argument("--root", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--confirmed", action="store_true")
    p = sub.add_parser("uninstall-request")
    p.add_argument("--root", required=True)
    p.add_argument("--launcher-pid", required=True, type=int)
    p = sub.add_parser("uninstall-worker")
    p.add_argument("--root", required=True)
    p.add_argument("--wait", nargs=2, required=True, type=int)
    p = sub.add_parser("uninstall-resume")
    p.add_argument("--root", required=True)
    p.add_argument("--confirmed", action="store_true")
    args = parser.parse_args(argv)
    try:
        need(os.name == "nt", "WINDOWS_REQUIRED", "实际安装操作仅支持 Windows。")
        if args.action == "install":
            answer = install(payload.verify_bundle(args.bundle, args.sha256), args.root, args.workspace,
                             args.desktop_shortcut == "yes", confirmed=args.confirmed)
        elif args.action in ("desktop", "mcp"):
            return launch(args.root, args.action, args.workspace)
        elif args.action == "mcp-config":
            print(configuration(args.root, args.workspace))
            return 0
        elif args.action == "rollback":
            answer = rollback(args.root, args.version, confirmed=args.confirmed)
        elif args.action == "uninstall-request":
            _prepare_worker(args.root, args.launcher_pid)
            return 0  # actual result belongs to the independent worker, not this dispatch
        else:
            if args.action == "uninstall-worker":
                _wait(args.wait)
                confirmed = True
            else:
                confirmed = args.confirmed
            answer = uninstall(args.root, confirmed=confirmed)
            WindowsHooks().message("已卸载登记的程序文件。用户工程与恢复记录未删除。")
        print(json.dumps(answer, ensure_ascii=True))
        return 0
    except (core.CandidateError, locks.LeaseError, OSError, ValueError) as exc:
        code = exc.code if isinstance(exc, core.CandidateError) else "INSTALL_BUSY" if isinstance(exc, locks.LeaseError) else "INSTALL_IO"
        # No exception strings, paths, project names or token values in diagnostics.
        guidance = {
            "WINDOWS_REQUIRED": "当前候选仅面向原生 Windows 11 x64 工作站，旧系统不支持运行此包。",
            "USER_DATA_CONFLICT": "请选择与程序、工程、用户配置和恢复记录均独立的位置；不要移动或删除记录。",
            "HOST_VERSION_CONFLICT": "管理入口发生变化。不要覆盖旧版或强行修改登记；交本地负责人核对分离、卸载和下一版候选。",
            "INSTALL_LIMIT": "安装登记达到安全上限；保留旧版，请负责人核对容量及文件清单。",
            "INSTALL_CHANGED": "已登记程序或登记已改变，保留现场，请负责人核对实际来源。",
            "USER_FOLDER_UNKNOWN": "无法核实用户数据目录，停止操作，保留工程。",
        }
        text = "未完成安装操作 (" + code + ")。" + guidance.get(
            code, "请先核对目录、空间、当前运行程序和已登记版本。")
        if args.action in ("uninstall-worker", "uninstall-resume", "install") and os.name == "nt":
            WindowsHooks().message(text)
        print(text, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
