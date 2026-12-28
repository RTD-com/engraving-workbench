"""A512: read-only dependency and privacy evidence for an ordinary CAD package.

Structural evidence is not a license opinion, an authorization to distribute,
a signature verification, or a native acceptance result. No extraction/import
of vendor code, installation, network access, or publication is performed.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys


def _sibling(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Unsafe trusted review module.")
    spec = importlib.util.spec_from_file_location("_a512_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


a509 = _sibling("a509_distribution")
builder, freeze, payload, core, win, need = (a509.builder, a509.freeze, a509.payload,
                                            a509.core, a509.win, a509.need)
MAX_RECORD = 2 * 1024**2
MAX_COMPONENT_NOTICES = 1024
MAX_SHARED = 16 * 1024**2
REVIEW_ITEMS = ("project_and_public_assets", "build_tools_and_runtime_rights",
                "qt_license_route", "qt_library_replacement_and_seal",
                "third_party_obligations_and_notice_access",
                "package_exclusions", "model_and_diagnostic_privacy")
COMPONENT_ITEMS = ("distribution_right", "bundled_components", "notice_delivery")
STATES = ("verified", "missing", "failed", "pending")


class _Sink:
    def write(self, raw):
        return len(raw)


class _Capture(BytesIO):
    def __init__(self, maximum):
        super().__init__()
        self.maximum = maximum

    def write(self, raw):
        need(self.tell() + len(raw) <= self.maximum, "A512_LIMIT",
             "实际受控元数据或共享成员超过预期长度。")
        return super().write(raw)


class RuntimeReadback:
    """Use S33's real wheel/RECORD mapping, but write nowhere.

    Compare every mapped file and generated RECORD with the A509-verified
    runtime inventory. Only bounded metadata and fixed Qt shared bytes are
    retained in memory; arbitrary source material is not exported.
    """
    def __init__(self, expected):
        self.expected = expected
        self.files = {}
        self.qt_owners = {}
        self.shared = {}
        self.shared_size = 0
        self.total = 0
        self.begin(None)

    def begin(self, metadata):
        self.metadata_name = metadata
        self.metadata = None
        self.current = {}

    @contextmanager
    def open(self, relative):
        name = relative.removeprefix("runtime/")
        need(relative.startswith("runtime/") and name in self.expected and name not in self.files,
             "A512_RUNTIME_SOURCE", "运行资源存在未登记、额外或重复的来源成员。")
        n, _ = self.expected[name]
        target = name.removeprefix(win.SITE + "/")
        if name == self.metadata_name or target in builder.qt_shared.MEMBERS:
            need(n <= builder.MAX_SMALL, "A512_LIMIT", "受控元数据或共享成员超量。")
            out = _Capture(n)
            yield out
            raw = out.getvalue()
            need(len(raw) == n, "A512_RUNTIME_SOURCE", "受控成员长度不同。")
            if name == self.metadata_name:
                self.metadata = raw
            else:
                self.shared_size += len(raw)
                need(self.shared_size <= MAX_SHARED, "A512_LIMIT", "共享组件总量超限。")
                self.shared[name] = raw
        else:
            yield _Sink()

    def record(self, relative, size, checksum):
        name = relative.removeprefix("runtime/")
        identity = size, checksum.hexdigest()
        need(relative.startswith("runtime/") and name not in self.files
             and self.expected.get(name) == identity, "A512_RUNTIME_SOURCE",
             "运行清单字节无法逐项关联到固定原档案。")
        self.files[name] = identity
        self.current[name] = identity
        self.total += size
        need(len(self.files) <= win.MAX_FILES and self.total <= win.MAX_TOTAL,
             "A512_LIMIT", "运行来源台账超限。")
        return checksum

    def generated(self, relative, raw):
        with self.open(relative) as out:
            out.write(raw)
        self.record(relative, len(raw), sha256(raw))

    def shared_bytes(self, relative, size, checksum):
        name = relative.removeprefix("runtime/")
        raw = self.shared.get(name)
        need(raw is not None and self.files.get(name) == (size, checksum)
             and len(raw) == size and core.digest(raw) == checksum,
             "A512_RUNTIME_SOURCE", "Qt 共享成员无法从实际前一原档案读回。")
        self.current[name] = size, checksum
        return raw

    def finish(self):
        need(self.files == self.expected, "A512_RUNTIME_SOURCE",
             "运行环境存在不能关联到固定原件的成员或缺项。")
        for target, owners in self.qt_owners.items():
            need(owners == set(builder.qt_shared.MEMBERS[target][0]),
                 "A512_RUNTIME_SOURCE", "Qt 共享成员缺少所登记的来源。")


def _member_notice(name, prefix):
    parts = name.casefold().split("/")
    # Many compiled wheels keep SPDX-named third-party notices under their
    # own licenses directory outside dist-info. These are candidates, not a
    # claim that every legal obligation has been enumerated.
    folders = {"license", "licenses", "licences", "licensing", "notices",
               "license_files", "third_party_licenses", "third_party_notices"}
    return (name.startswith(prefix + "/licenses/") or not folders.isdisjoint(parts[:-1])
            or re.match(r"^(?:license|licence|copying|notice|copyright|authors|third[-_]?party[-_]?(?:notices|licenses))(?:$|[_.-])",
                        parts[-1]) is not None)


def _notice_rows(names, members):
    need(len(names) <= MAX_COMPONENT_NOTICES, "A512_LIMIT", "组件许可通知数量超限。")
    rows = []
    for name in sorted(names):
        need(name in members, "A512_NOTICE_MISSING", "许可通知未出现在实际部署成员中。")
        size, digest = members[name]
        # Do not echo arbitrary producer-supplied metadata text, filenames,
        # absolute locations, repository URLs or personal identifiers.
        rows.append({"member_key_sha256": core.digest(name.encode("utf-8")),
                     "bytes": size, "sha256": digest})
    return rows


def _wheel_notice_evidence(info, metadata, members):
    prefix = win.SITE + "/" + info.info
    name = prefix + "/METADATA"
    need(isinstance(metadata, bytes) and members.get(name) == (len(metadata), core.digest(metadata)),
         "A512_RUNTIME_SOURCE", "许可声明元数据不属于实际运行清单。")
    headers = builder._headers(metadata)
    version = builder._single(headers, "Metadata-Version")
    match = re.fullmatch(r"([1-9][0-9]?)\.([0-9]{1,2})", version or "")
    need(match is not None, "A512_LICENSE_METADATA", "许可元数据版本不能核对。")
    modern = tuple(map(int, match.groups())) >= (2, 4)
    expressions = headers.get_all("License-Expression", [])
    legacy = headers.get_all("License", [])
    notice_fields = headers.get_all("License-File", [])
    need(len(expressions) <= 1 and len(legacy) <= 1 and len(notice_fields) <= MAX_COMPONENT_NOTICES,
         "A512_LICENSE_METADATA", "许可元数据重复或超限。")
    declaration = "absent"
    if expressions:
        expression = str(expressions[0]).strip()
        need(0 < len(expression) <= 1024 and expression.isascii()
             and re.fullmatch(r"[A-Za-z0-9.()+ \-:]+", expression) is not None,
             "A512_LICENSE_METADATA", "许可表达式不是有界受控格式。")
        # This is a format/category check, not a full SPDX validator, grant or
        # choice of the terms of an OR/WITH expression.
        declaration = "expression_present" if modern and not legacy else "conflicting_or_legacy_fields"
    elif legacy or any(str(c).startswith("License ::") for c in headers.get_all("Classifier", [])):
        declaration = "legacy_metadata"
    notices = {path for path in members if _member_notice(path, prefix)}
    declared = set()
    aliases = set()
    for field in notice_fields:
        raw = str(field)
        need(raw == raw.strip() and builder._literal_member(raw)
             and raw.casefold() not in aliases, "A512_LICENSE_METADATA",
             "许可通知声明含无效路径或重复别名。")
        aliases.add(raw.casefold())
        choices = [prefix + "/licenses/" + raw]
        if not modern:
            choices.append(prefix + "/" + raw)
        present = [choice for choice in choices if choice in members]
        need(len(present) == 1, "A512_NOTICE_MISSING", "声明的许可通知缺失或存在歧义。")
        declared.add(present[0])
    notices.update(declared)
    return {"metadata_sha256": core.digest(metadata), "declaration": declaration,
            "declared_notice_count": len(declared), "notices": _notice_rows(notices, members),
            "legal_right": "not_verified_by_tool"}


def _component(identifier, version, archive_sha, evidence):
    return {"component": identifier, "version": version, "archive_sha256": archive_sha,
            "evidence_sha256": core.digest(core._json(evidence)), **evidence}


def _python(source, expected, python, stage, hosts):
    with builder._archive(source, expected) as (archive, files, _, witness):
        required = {win.PYTHON, "python312.dll", "python3.dll", win.STDLIB, win.PTH, "LICENSE.txt"}
        need(required <= files.keys() and len(files) <= 96
             and all("/" not in name and win._file_allowed(name) for name in files),
             "A512_RUNTIME_SOURCE", "CPython 原档案不在已登记普通运行范围。")
        if win.CATALOG in files:
            need((source.name, expected) == builder.CATALOG_EMBED and
                 files[win.CATALOG].file_size == win.CATALOG_SEAL[0],
                 "A512_RUNTIME_SOURCE", "CPython 目录证据不符。")
        stage.begin(None)
        for name, entry in sorted(files.items()):
            digest = builder._file_bytes(archive, entry, stage, "runtime/" + name,
                                         native=Path(name).suffix.lower() in builder.WHEEL_NATIVE)
            row = hosts.get(name)
            need(row is not None and (row["bytes"], row["sha256"]) == (entry.file_size, digest.hexdigest()),
                 "A512_RUNTIME_SOURCE", "管理运行时不是同一 CPython 原件。")
        need(set(hosts) == set(files) | payload.HOST_FILES | payload.LAUNCHERS,
             "A512_RUNTIME_SOURCE", "管理运行时含非来源登记成员。")
        evidence = {"metadata_sha256": None, "declaration": "embedded_license",
                    "declared_notice_count": 1,
                    "notices": _notice_rows({"LICENSE.txt"}, stage.current),
                    "legal_right": "not_verified_by_tool"}
    witness.check()
    return _component("cpython-embed", python, expected, evidence), witness


def collect(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha):
    frozen = freeze.capture(source, commit, tree, extra=(freeze.INPUT_INDEX,))
    bundle = payload.verify_bundle(bundle_path, bundle_sha)
    need(bundle.data["commit"] == commit and bundle.data["tree"] == tree and
         core._independent(frozen.root, bundle.source), "A512_BINDING", "安装资源不是独立冻结候选。")
    frozen.compare(bundle.candidate)
    for name in payload.HOST_FILES:
        raw = frozen.files["scripts/" + name][0]
        row = bundle.hosts[name]
        need((row["bytes"], row["sha256"]) == (len(raw), core.digest(raw)),
             "A512_BINDING", "管理源码不属于冻结文件树。")
    input_path = core._literal(inputs)
    input_raw, input_stamp = core._read(input_path, core.MAX_META)
    need(input_raw == frozen.files[freeze.INPUT_INDEX][0],
         "A512_BINDING", "原档案索引不是冻结版本。")
    lock = bundle.candidate.payload["requirements.lock"]
    pins = core._pins(lock.decode("utf-8").splitlines())
    python, (embed, embed_sha), wheels, stamp = builder._inputs(input_path, inputs_sha, pins)
    need(stamp == input_stamp, "A512_BINDING", "来源索引在核对中改变。")
    payload.verify_runtime_archive(bundle)
    stage = RuntimeReadback(bundle.runtime_files)
    component, witness = _python(embed, embed_sha, python, stage, bundle.hosts)
    components, witnesses = [component], [witness]
    metadata = {}
    expanded = stage.total
    for key, (file, digest, info) in sorted(wheels.items()):
        stage.begin(win.SITE + "/" + info.info + "/METADATA")
        # Actual S33 RECORD, wheel tag, member mapping, omissions and exact
        # Qt ownership rules are reused. The sink compares, not installs.
        depends, size, proof, _ = builder._wheel(file, digest, info, python, stage)
        expanded += size
        need(expanded <= win.MAX_TOTAL, "A512_LIMIT", "全部原档案成员总量超限。")
        metadata[key] = depends
        witnesses.append(proof)
        evidence = _wheel_notice_evidence(info, stage.metadata, stage.current)
        components.append(_component("wheel:" + key, info.version, digest, evidence))
    builder.requirements.check_dependencies(pins, metadata, python)
    stage.finish()
    for proof in witnesses:
        proof.check()
    need(core._read(input_path, core.MAX_META) == (input_raw, input_stamp),
         "A512_BINDING", "来源索引晚变。")
    frozen.check()
    bundle.source.check()
    # Re-read total seal (including every bootstrap member) and exact runtime
    # archive through the existing no-follow resource verifier.
    actual = payload.verify_bundle(bundle_path, bundle_sha)
    need(actual.runtime_files == bundle.runtime_files and actual.data == bundle.data,
         "A512_BINDING", "安装资源晚变。")
    for proof in witnesses:
        proof.check()
    need(core._read(input_path, core.MAX_META) == (input_raw, input_stamp),
         "A512_BINDING", "原档案索引晚变。")
    frozen.check()
    identity = {"version": bundle.version, "commit": commit, "tree": tree,
                "bundle_sha256": bundle_sha, "lock_sha256": core.digest(lock),
                "inputs_sha256": inputs_sha, "runtime_manifest_sha256": bundle.runtime_sha}
    inventory = {"identity": identity, "components": components}
    return {"status": "inventory_only", **inventory,
            "inventory_sha256": core.digest(core._json(inventory)),
            "runtime_origin_members_match": True, "release_authorized": False,
            "legal_right": "not_verified_by_tool", "native_execution_by_this_tool": False}


def _review_item(value):
    need(type(value) is dict and set(value) == {"state", "record_sha256"}
         and type(value["state"]) is str and value["state"] in STATES
         and (value["record_sha256"] is None or core.sha(value["record_sha256"])),
         "A512_RECORD_INVALID", "本地许可复核记录字段无效。")
    need(value["state"] != "verified" or core.sha(value["record_sha256"]),
         "A512_RECORD_INVALID", "已核状态缺少独立原记录摘要。")
    return value["state"]


def check_record(record, expected, identity, inventory):
    components = inventory["components"]
    expected_rows = {row["component"]: row for row in components}
    if record is None and expected is None:
        return sorted([f"{key}:{item}" for key in expected_rows for item in COMPONENT_ITEMS]
                      + list(REVIEW_ITEMS))
    need(record is not None and core.sha(expected), "A512_RECORD_INVALID",
         "须同时提供本地核对记录和独立预期摘要。")
    raw, _ = core._read(core._literal(record), MAX_RECORD)
    need(core.digest(raw) == expected, "A512_RECORD_INVALID", "本地许可核对记录摘要不同。")
    data = core._read_json(raw)
    need(type(data) is dict and set(data) == {"schema", "identity", "inventory_sha256",
             "components", "reviews"} and type(data["schema"]) is int and data["schema"] == 1
         and data["identity"] == identity and data["inventory_sha256"] == inventory["inventory_sha256"],
         "A512_RECORD_BINDING", "核对记录不属于此冻结安装包或许可目录。")
    rows = data["components"]
    need(type(rows) is list and len(rows) == len(expected_rows), "A512_RECORD_BINDING",
         "复核组件数量不完整。")
    seen, blockers = set(), []
    for item in rows:
        need(type(item) is dict and set(item) == {"component", "archive_sha256", "evidence_sha256",
                                                *COMPONENT_ITEMS}
             and type(item["component"]) is str and item["component"] in expected_rows
             and item["component"] not in seen, "A512_RECORD_BINDING", "复核组件缺失、额外或重复。")
        key = item["component"]
        seen.add(key)
        expected_row = expected_rows[key]
        need(item["archive_sha256"] == expected_row["archive_sha256"] and
             item["evidence_sha256"] == expected_row["evidence_sha256"],
             "A512_RECORD_BINDING", "组件原档案或通知证据已变化。")
        for field in COMPONENT_ITEMS:
            if _review_item(item[field]) != "verified":
                blockers.append(f"{key}:{field}")
    review = data["reviews"]
    need(type(review) is dict and set(review) == set(REVIEW_ITEMS),
         "A512_RECORD_INVALID", "项目、工具链、三方义务、隐私或包装复核缺项。")
    for key in REVIEW_ITEMS:
        if _review_item(review[key]) != "verified":
            blockers.append(key)
    return sorted(blockers)


def review(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha,
           approved, setup_sha, downloaded, a509_record=None, a509_record_sha=None,
           record=None, record_sha=None):
    before = a509.review(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha,
                         approved, setup_sha, downloaded, a509_record, a509_record_sha)
    inventory = collect(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha)
    identity = before["identity"]
    need(all(identity[key] == value for key, value in inventory["identity"].items()),
         "A512_BINDING", "许可清单与独立安装器复核不是同一候选。")
    blockers = check_record(record, record_sha, identity, inventory)
    # A509 independently verified both files and the original review; recheck
    # after the longer archive walk so a late substitution is not asserted.
    after = a509.review(source, commit, tree, bundle_path, bundle_sha, inputs, inputs_sha,
                        approved, setup_sha, downloaded, a509_record, a509_record_sha)
    need(before == after, "A512_BINDING", "独立分发证据在核对中改变。")
    need(blockers == check_record(record, record_sha, identity, inventory),
         "A512_RECORD_BINDING", "本地许可审核在核对中改变。")
    blockers = sorted(blockers + ["a509:" + key for key in after["blockers"]])
    return {**inventory, "identity": identity,
            "status": "blocked_pending_review" if blockers else "records_complete_only",
            "blockers": blockers, "release_authorized": False,
            "legal_right": "local_records_only_not_verified_by_tool",
            "additional_local_gates": ["A120", "A514", "A515"]}


GUIDANCE = {
    "A512_BINDING": "先保留材料，重新核对同一冻结源码和安装资源。",
    "A512_RUNTIME_SOURCE": "停止分发，核对每个实际部署成员的固定来源和字节。",
    "A512_LIMIT": "材料超出受控审核范围，交本地负责人复核。",
    "A512_LICENSE_METADATA": "许可元数据含歧义或无效字段，需本地核实原件。",
    "A512_NOTICE_MISSING": "许可通知缺少或冲突，不能分发该资源。",
    "A512_RECORD_BINDING": "复核记录不属于此候选或组件，请重新核对。",
    "A512_RECORD_INVALID": "补独立、完整、无敏感原文的本地审核记录。",
    "A512_REFUSED": "证据不能可靠核对；不要发布、重建或覆盖用户数据。",
}


def main(argv=None):
    parser = a509.Parser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for mode in ("inventory", "review"):
        p = subs.add_parser(mode)
        for key in ("source", "commit", "tree", "bundle", "bundle-sha", "inputs", "inputs-sha"):
            p.add_argument("--" + key, required=True)
        if mode == "review":
            for key in ("approved-setup", "setup-sha", "downloaded-setup"):
                p.add_argument("--" + key, required=True)
            for key in ("a509-record", "a509-record-sha", "record", "record-sha"):
                p.add_argument("--" + key)
    try:
        args = parser.parse_args(argv)
        common = (args.source, args.commit, args.tree, args.bundle, args.bundle_sha, args.inputs, args.inputs_sha)
        answer = (collect(*common) if args.action == "inventory" else
                  review(*common, args.approved_setup, args.setup_sha, args.downloaded_setup,
                         args.a509_record, args.a509_record_sha, args.record, args.record_sha))
    except (OSError, ValueError, TypeError, KeyError, struct.error, RuntimeError, subprocess.SubprocessError) as exc:
        code = getattr(exc, "code", None)
        code = code if type(code) is str and code in GUIDANCE else "A512_REFUSED"
        print(json.dumps({"status": "refused", "code": code, "correction": GUIDANCE[code],
                          "release_authorized": False}, ensure_ascii=True))
        return 1
    print(json.dumps(answer, ensure_ascii=True, sort_keys=True))
    # Inventory is informative only (not a release gate).
    return 1 if answer["status"] == "blocked_pending_review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
