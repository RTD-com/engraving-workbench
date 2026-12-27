"""Read-only A509 distribution review; never build, sign, install or release.

The independent approved digests and reviewed records come from the local
release responsible person. A record is checked for binding/completeness,
not treated as cryptographic or Windows acceptance by this script.
"""
import argparse
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys


def _sibling(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Unsafe trusted review module.")
    spec = importlib.util.spec_from_file_location("_a509_distribution_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


engine = _sibling("a119_candidate")
freeze = _sibling("a509_source")
builder = _sibling("build_windows_runtime")
payload, core, win, need = engine.payload, engine.core, engine.win, engine.need
MAX_SETUP = win.MAX_TOTAL + 128 * 1024**2
MAX_RECORD = 128 * 1024
T11 = ("clean_install", "non_system_path", "unicode_path", "multi_display",
       "manual_save_reopen", "real_mcp", "recovery", "upgrade", "rollback",
       "uninstall", "download_trial")
STATES = ("verified", "missing", "failed", "pending")


def platforms():
    """No installed result or version-specific support is inferred."""
    return [
        {"system": "Windows 11", "architecture": "x64", "min_build": 22000,
         "candidate": "primary_target", "support": "local_acceptance_pending",
         "requirements": ["native_workstation", "standard_user", "local_fixed_ntfs"]},
        {"system": "Windows 10", "architecture": "not_selected",
         "candidate": "separate_evaluation", "support": "not_supported_by_current_package",
         "requirements": ["exact_build_and_architecture", "dependency_review", "independent_native_tests"]},
        {"system": "Windows 7", "architecture": "not_selected",
         "candidate": "separate_feasibility_review", "support": "not_supported_by_current_package",
         "requirements": ["runtime_feasibility", "graphics_and_ipc", "maintenance_review"]},
    ]


def dependency_matrix(lock, inputs, expected, *, verify_archives=False):
    """Derive the table from the actual full lock and exact S33 input schema.

    Filename tags and hashes are not evidence of platform native execution,
    upstream publisher signature, vulnerability status or redistribution rights.
    """
    pins = core._pins(lock.decode("utf-8").splitlines())
    path = core._literal(inputs)
    python, (embed, embed_sha), wheels, stamp = builder._inputs(path, expected, pins)
    if verify_archives:
        for file, digest in ((embed, embed_sha), *((f, d) for f, d, _ in wheels.values())):
            _, observed, _ = payload.hash_file(file, builder.MAX_ARCHIVE)
            need(observed == digest, "INPUT_ARCHIVE_MISMATCH", "固定来源档案实际摘要不匹配。")
        need(core._read(path, core.MAX_META)[1] == stamp, "INPUT_CHANGED", "来源索引在检查期间改变。")
    source_state = "archive_bytes_match" if verify_archives else "declared_only"
    return {
        "python": {"version": python, "archive": embed.name, "sha256": embed_sha,
                   "target": "CPython_windows_x64_embed", "source_state": source_state},
        "wheels": [
            {"distribution": key, "version": info.version, "archive": file.name,
             "tags": sorted(info.tags), "sha256": digest,
             "source_state": source_state, "native_compatibility": "not_verified",
             "redistribution_right": "not_verified"}
            for key, (file, digest, info) in sorted(wheels.items())
        ],
        "lock_sha256": core.digest(lock), "inputs_sha256": expected,
        "native_execution": "not_verified", "old_system_compatibility": "not_verified",
    }


def _setup(path, version, digest):
    file = core._literal(path)
    need(file.name == f"EngravingWorkbench-Setup-{version}-win-x64.exe",
         "SETUP_NAME", "只接受本冻结版本的正式安装器命名；不要以 Wheel 或 ZIP 替代。")
    need(core.sha(digest), "SETUP_DIGEST", "缺少独立批准的安装器 SHA-256。")
    h = sha256()
    size = 0
    with payload.read_witness(file, limit=MAX_SETUP) as (stream, first):
        header = stream.read(65536)
        size += len(header)
        h.update(header)
        # Inno's loader may be x86 even when its managed runtime is native
        # x64. This is only a minimal bounded PE sanity check, not an installer
        # signature, proof of content, or support for the loader architecture.
        need(len(header) >= 64 and header[:2] == b"MZ", "SETUP_FORMAT", "不是 Windows PE 容器。")
        pos = struct.unpack_from("<I", header, 0x3c)[0]
        need(64 <= pos <= len(header) - 26 and header[pos:pos+4] == b"PE\0\0",
             "SETUP_FORMAT", "安装器 PE 头无效。")
        machine = struct.unpack_from("<H", header, pos+4)[0]
        flags = struct.unpack_from("<H", header, pos+22)[0]
        magic = struct.unpack_from("<H", header, pos+24)[0]
        need((machine, magic) in ((0x14c, 0x10b), (0x8664, 0x20b))
             and flags & 2 and not flags & 0x2000, "SETUP_FORMAT", "PE 容器不属于可执行 Setup。")
        while block := stream.read(payload.CHUNK):
            size += len(block)
            need(size <= first.st_size, "RESOURCE_CHANGED", "安装器读取期间变化。")
            h.update(block)
        need(size == first.st_size and h.hexdigest() == digest, "SETUP_DIGEST",
             "实际安装器与独立批准摘要不同。")
        identity = core._identity(first)
    return size, identity


def _record_state(item, fields=()):
    need(type(item) is dict and set(item) == {"state", "record_sha256", *fields}
         and item["state"] in STATES, "EVIDENCE_INVALID", "人工复核记录字段不符。")
    if item["state"] == "verified":
        need(core.sha(item["record_sha256"]), "EVIDENCE_INVALID", "缺少复核原记录的摘要。")
    else:
        need(item["record_sha256"] is None or core.sha(item["record_sha256"]),
             "EVIDENCE_INVALID", "复核原记录摘要不符。")
    return item["state"]


def check_record(record, expected, identity):
    if record is None and expected is None:
        return {"source_review": "missing", "setup_payload_review": "missing",
                "authenticode_review": "missing", "a118_review": "missing",
                "windows11_review": "missing"}
    need(record is not None and core.sha(expected), "EVIDENCE_INVALID",
         "需同时提供独立本地复核记录与其预期摘要。")
    raw, _ = core._read(core._literal(record), MAX_RECORD)
    need(core.digest(raw) == expected, "EVIDENCE_DIGEST", "本地复核记录已改变。")
    value = core._read_json(raw)
    need(type(value) is dict and set(value) == {"schema", "identity", "source", "setup_payload",
             "signature", "a118", "windows11"} and type(value["schema"]) is int and value["schema"] == 1
         and value["identity"] == identity, "EVIDENCE_BINDING", "复核记录不是本冻结候选。")
    source = _record_state(value["source"])
    setup = _record_state(value["setup_payload"])
    a118 = _record_state(value["a118"])
    sig = value["signature"]
    signature = _record_state(sig, ("publisher_cert_sha256", "timestamp_state"))
    need(sig["timestamp_state"] in STATES
         and (sig["publisher_cert_sha256"] is None or core.sha(sig["publisher_cert_sha256"])),
         "EVIDENCE_INVALID", "签名记录的发布者证书摘要或时间戳状态无效。")
    if signature == "verified":
        need(core.sha(sig["publisher_cert_sha256"]) and sig["timestamp_state"] == "verified",
             "EVIDENCE_INVALID", "已复核签名须有发布者证书和可信时间戳证据。")
    t = value["windows11"]
    native = _record_state(t, ("build", "architecture", "checks"))
    need(t["architecture"] in ("x64", "unknown") and
         (t["build"] is None or type(t["build"]) is int and 22000 <= t["build"] <= 1_000_000)
         and type(t["checks"]) is dict and set(t["checks"]) == set(T11)
         and all(x in ("passed", "failed", "pending", "skipped") for x in t["checks"].values()),
         "EVIDENCE_INVALID", "Windows 11 环境及必验项记录无效。")
    if native == "verified":
        need(t["architecture"] == "x64" and t["build"] is not None
             and all(x == "passed" for x in t["checks"].values()),
             "EVIDENCE_INCOMPLETE", "原生复核仍有未通过/跳过项。")
    # Never return raw evidence, user details, full cert, record paths or
    # environmental identifiers. 'recorded' is not a new pass statement.
    return {"source_review": source, "setup_payload_review": setup, "authenticode_review": signature,
            "a118_review": a118, "windows11_review": native}


def review(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha,
           approved, setup_sha, downloaded, record=None, record_sha=None):
    frozen = freeze.capture(source, commit, tree, extra=(freeze.INPUT_INDEX,))
    bundle = payload.verify_bundle(bundle_path, bundle_sha)
    need(bundle.data["commit"] == commit and bundle.data["tree"] == tree
         and core._independent(frozen.root, bundle.source), "BUNDLE_BINDING",
         "安装资源不是独立的冻结公开源码。")
    frozen.compare(bundle.candidate)
    payload.verify_runtime_archive(bundle)
    for name in payload.HOST_FILES:
        expected = frozen.files["scripts/" + name][0]
        row = bundle.hosts[name]
        need((row["bytes"], row["sha256"]) == (len(expected), core.digest(expected)),
             "HOST_SOURCE_MISMATCH", "管理程序源码与冻结文件树不符。")
    input_raw, _ = core._read(core._literal(inputs), core.MAX_META)
    need(input_raw == frozen.files[freeze.INPUT_INDEX][0], "INPUT_SOURCE_MISMATCH",
         "S33 原档案索引不是冻结版本的原始索引。")
    lock = bundle.candidate.payload["requirements.lock"]
    dependencies = dependency_matrix(lock, inputs, inputs_sha, verify_archives=True)
    approved_size, approved_id = _setup(approved, bundle.version, setup_sha)
    downloaded_size, downloaded_id = _setup(downloaded, bundle.version, setup_sha)
    need(approved_id != downloaded_id and approved_size == downloaded_size,
         "DOWNLOAD_NOT_INDEPENDENT", "批准安装器与实际下载件必须是两个独立普通文件。")
    identity = {"version": bundle.version, "commit": commit, "tree": tree,
                "bundle_sha256": bundle_sha, "setup_sha256": setup_sha,
                "lock_sha256": dependencies["lock_sha256"], "inputs_sha256": inputs_sha,
                "runtime_manifest_sha256": bundle.runtime_sha}
    records = check_record(record, record_sha, identity)
    frozen.check()
    # Re-read both exact assets after the slower reviewed-evidence check.
    need(_setup(approved, bundle.version, setup_sha) == (approved_size, approved_id)
         and _setup(downloaded, bundle.version, setup_sha) == (downloaded_size, downloaded_id),
         "RESOURCE_CHANGED", "安装器或下载物晚变。")
    bundle.source.check()
    for name in payload.BUNDLE_FILES:
        bundle.verify_resource(name)
    blockers = sorted(name for name, state in records.items() if state != "verified")
    return {"status": "review_records_complete" if not blockers else "blocked_pending_review",
            "identity": identity, "setup_bytes": approved_size, "download_bytes_match": True,
            "frozen_source_and_resources_match": True, "dependency_archive_bytes_match": True,
            "recorded_reviews_only": records, "blockers": blockers,
            "platforms": platforms(), "release_authorized": False,
            "additional_local_gates": ["A120", "A512", "A514", "A515"], "native_execution_by_this_tool": False}


def installed_status(root_path, workspace=None, *, hooks=None):
    root = engine.installed_root(root_path)
    expected = engine._entry_state(root)[0]["lease"]
    with engine.locks.lease(root.path / engine.LEASE, expected=expected):
        state, raw, stamp = engine._entry_state(root)
        need(state["lease"] == expected, "INSTALL_CHANGED", "安装租约身份已变化。")
        if state["phase"] != "installed":
            return {"status": "uninstall_incomplete", "version": state["active"], "launch_ready": False,
                    "release_authorized": False}
        project = core.Directory.capture(workspace if workspace is not None else state["workspace"])
        need(core._independent(root, project), "USER_DATA_CONFLICT", "安装和工程目录必须独立。")
        _, runtime = engine._bound(root, project, state, state["active"], hooks=hooks)
        runtime.check()
        project.check()
        need(core._read(root.path / engine.STATE, engine.MAX_STATE) == (raw, stamp),
             "INSTALL_CHANGED", "安装登记晚变。")
        # If on native Windows, compare the actual registered uninstall entry;
        # an unavailable or unexpected registry is not a successful diagnosis.
        if hooks is not None or os.name == "nt":
            hooks = hooks if hooks is not None else engine.WindowsHooks()
            need(hooks.reg() == engine._registry(root, state), "REGISTRY_CONFLICT", "实际系统卸载登记不符。")
        else:
            return {"status": "files_only", "version": state["active"], "launch_ready": False,
                    "release_authorized": False}
        return {"status": "registered_files_match", "version": state["active"],
                "known_versions": len(state["versions"]), "workspace_independent": True,
                "launch_ready": False, "native_execution_by_this_tool": False, "release_authorized": False}


GUIDANCE = {
    "BUILD_SOURCE": "请使用批准的冻结公开源码及普通干净副本。",
    "BUILD_SOURCE_MISMATCH": "请清除构建副本中未登记的运行源码，重新核对原冻结字节。",
    "BUILD_SOURCE_CHANGED": "先保留现场，重新冻结同一版本的源码。",
    "HOST_SOURCE_MISMATCH": "管理脚本版本不一致，不要覆盖旧版。",
    "INPUT_SOURCE_MISMATCH": "核对冻结提交对应的 S33 原档案索引，禁止混用旧版本。",
    "INPUT_ARCHIVE_MISMATCH": "来源档案不同，须从独立可信发布来源核对。",
    "SETUP_NAME": "选择同版批准的标准 Setup EXE，不能以 Wheel/ZIP 替代。",
    "SETUP_FORMAT": "保留文件，重新核对真正的安装器及签名。",
    "SETUP_DIGEST": "停止分发，复核批准包和下载包。",
    "DOWNLOAD_NOT_INDEPENDENT": "在另一普通目录保存实际下载的独立副本。",
    "EVIDENCE_BINDING": "复核记录不是此候选；不要套用历史验收。",
    "EVIDENCE_DIGEST": "人工复核记录被更改，重新取得独立预期摘要。",
    "EVIDENCE_INVALID": "补全严格模板所要求的真实本地记录，不猜测通过。",
    "EVIDENCE_INCOMPLETE": "必验项未全通过；不能宣称系统支持或批准发版。",
    "USER_DATA_CONFLICT": "保持工程、程序、配置和恢复目录独立，禁止迁移或删除数据。",
    "HOST_VERSION_CONFLICT": "管理入口发生变化，请本地负责人单独评审恢复或重装。",
    "INSTALL_CHANGED": "先保留现场，核对安装登记及拥有文件；不要手工覆盖。",
    "REGISTRY_CONFLICT": "系统卸载登记不符，不要删除或接管陌生登记。",
    "RESOURCE_CHANGED": "输入在核对期间发生变化，保留现场；本次未复核。",
    "BUNDLE_BINDING": "源码文件树和安装资源的候选身份不一致。",
    "BUNDLE_SHA_MISMATCH": "从独立批准渠道核对安装资源总清单摘要。",
    "INPUT_MANIFEST_SHA_MISMATCH": "核对独立取得的原档案索引摘要。",
    "RESOURCE_MISMATCH": "已登记文件字节或身份不符，停止使用。",
    "RUNTIME_ARCHIVE": "运行环境压缩档成员与逐文件清单不符，不进行安装。",
    "INSTALL_BUSY": "安装程序正在使用，请明确退出后再检查；不强制结束。",
    "UNSAFE_PATH": "只接受普通独立绝对路径，不追随链接或别名。",
    "REVIEW_REFUSED": "无法核实输入或安装登记，请本地负责人保留现场并检查。",
}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise core.CandidateError("REVIEW_REFUSED", "检查参数无效。")


def main(argv=None):
    p = Parser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("platforms")
    m = sub.add_parser("matrix")
    for key in ("lock", "inputs", "inputs-sha"):
        m.add_argument("--" + key, required=True)
    v = sub.add_parser("review")
    for key in ("source", "commit", "tree", "bundle", "bundle-sha", "inputs", "inputs-sha",
                "approved-setup", "setup-sha", "downloaded-setup"):
        v.add_argument("--" + key, required=True)
    v.add_argument("--record")
    v.add_argument("--record-sha")
    i = sub.add_parser("installed-status")
    i.add_argument("--root", required=True)
    i.add_argument("--workspace")
    try:
        args = p.parse_args(argv)
        if args.action == "platforms":
            result = {"status": "declared_targets_only", "platforms": platforms(), "release_authorized": False}
        elif args.action == "matrix":
            lock, _ = core._read(core._literal(args.lock), core.MAX_FILE)
            result = {"status": "declared_dependency_matrix", **dependency_matrix(lock, args.inputs, args.inputs_sha),
                      "release_authorized": False}
        elif args.action == "installed-status":
            result = installed_status(args.root, args.workspace)
        else:
            result = review(args.source, args.commit, args.tree, args.bundle, args.bundle_sha, args.inputs,
                            args.inputs_sha, args.approved_setup, args.setup_sha, args.downloaded_setup,
                            args.record, args.record_sha)
    except (OSError, ValueError, struct.error, TypeError, KeyError, subprocess.SubprocessError,
            engine.locks.LeaseError) as exc:
        code = "INSTALL_BUSY" if isinstance(exc, engine.locks.LeaseError) else getattr(exc, "code", "REVIEW_REFUSED")
        code = code if code in GUIDANCE else "REVIEW_REFUSED"
        print(json.dumps({"status": "refused", "code": code, "correction": GUIDANCE[code],
                          "release_authorized": False}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 1 if result["status"] in ("blocked_pending_review", "uninstall_incomplete") else 0


if __name__ == "__main__":
    raise SystemExit(main())
