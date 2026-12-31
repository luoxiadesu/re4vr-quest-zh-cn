#!/usr/bin/env python3
"""
Install or roll back the Resident Evil 4 VR (Meta Quest) zh-CN patch via ADB
using ZIP32 in-place append on patch.203.com.Armature.VR4.obb.

No 4.2 GB OBB transfer is required; the original ZIP Central Directory (~280 bytes)
is backed up locally before modification so rollback restores the exact original file.

Usage:
    python scripts/deploy_quest_adb.py --install [--device <serial_or_ip:port>] [--adb <path>]
    python scripts/deploy_quest_adb.py --rollback [--device <serial_or_ip:port>] [--adb <path>]
    python scripts/deploy_quest_adb.py --backup [--device <serial_or_ip:port>] [--adb <path>]
    python scripts/deploy_quest_adb.py --selftest
"""

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PAK = os.path.join(REPO_ROOT, "release", "pakchunk0-Android_ETC2_P.pak")
DEFAULT_BACKUP_DIR = os.path.join(REPO_ROOT, "backup")
DEFAULT_OBB_REMOTE = "/sdcard/Android/obb/com.Armature.VR4/patch.203.com.Armature.VR4.obb"
ZIP_ENTRY_NAME = "VR4/Content/Paks/pakchunk0-Android_ETC2_P.pak"
PACKAGE_NAME = "com.Armature.VR4"


def resolve_adb(explicit_adb: str | None) -> str:
    if explicit_adb:
        if not os.path.exists(explicit_adb):
            raise FileNotFoundError(f"adb not found at: {explicit_adb}")
        return explicit_adb
    found = shutil.which("adb")
    if found:
        return found
    raise FileNotFoundError("adb not found in PATH. Pass --adb /path/to/adb or add Android platform-tools to PATH.")


def run_adb(adb: str, device: str | None, *args, binary: bool = False):
    cmd = [adb]
    if device:
        cmd += ["-s", device]
    cmd += list(args)
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ADB command failed ({' '.join(cmd)}): {err}")
    return r.stdout if binary else r.stdout.decode("utf-8", errors="replace")


def resolve_device(adb: str, explicit_device: str | None) -> str:
    if explicit_device:
        if ":" in explicit_device:
            subprocess.run([adb, "connect", explicit_device], check=False)
        return explicit_device
    out = run_adb(adb, None, "devices")
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    if len(devices) == 1:
        return devices[0]
    if not devices:
        raise RuntimeError("No ADB device connected. Connect Quest via USB or run `adb connect <ip>:<port>` first.")
    raise RuntimeError(f"Multiple ADB devices connected ({', '.join(devices)}). Specify one with --device.")


def parse_eocd(tail: bytes, total_size: int, tail_start: int) -> dict:
    idx = tail.rfind(b"PK\x05\x06")
    if idx < 0:
        raise ValueError("ZIP EOCD signature not found in OBB tail.")
    _, _, _, total_entries, cd_size, cd_offset, comment_len = struct.unpack_from("<HHHHIIH", tail, idx + 4)
    if cd_offset + cd_size != tail_start + idx:
        raise ValueError(f"Unexpected ZIP Central Directory bounds: {cd_offset}+{cd_size} != {tail_start + idx}")
    return {
        "total_entries": total_entries,
        "cd_size": cd_size,
        "cd_offset": cd_offset,
        "eocd_offset": tail_start + idx,
        "orig_tail_from_cd": tail[cd_offset - tail_start : idx + 22 + comment_len],
        "orig_total_size": total_size,
    }


def build_zip_append_blob(orig_cd: bytes, orig_entries: int, cd_offset: int, entry_name: str, payload: bytes) -> bytes:
    name_b = entry_name.encode("utf-8")
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    size = len(payload)
    dos_time = (14 << 11) | (0 << 5) | 0
    dos_date = ((2026 - 1980) << 9) | (12 << 5) | 31

    local_hdr = struct.pack(
        "<4sHHHHHIIIHH",
        b"PK\x03\x04", 20, 0, 0, dos_time, dos_date, crc, size, size, len(name_b), 0
    ) + name_b

    new_cd_offset = cd_offset + len(local_hdr) + size
    if new_cd_offset + len(orig_cd) + 1024 >= 0xFFFFFFFF:
        raise ValueError(f"Patched OBB would exceed 4 GiB ZIP32 limit ({new_cd_offset} bytes).")

    new_cd_entry = struct.pack(
        "<4sHHHHHHIIIHHHHHII",
        b"PK\x01\x02", 20, 20, 0, 0, dos_time, dos_date, crc, size, size,
        len(name_b), 0, 0, 0, 0, 0, cd_offset
    ) + name_b

    full_cd = orig_cd + new_cd_entry
    new_entries = orig_entries + 1
    eocd = struct.pack(
        "<4sHHHHIIH",
        b"PK\x05\x06", 0, 0, new_entries, new_entries, len(full_cd), new_cd_offset, 0
    )
    return local_hdr + payload + full_cd + eocd


def backup_obb_tail(adb: str, device: str, obb_remote: str, backup_dir: str):
    os.makedirs(backup_dir, exist_ok=True)
    meta_path = os.path.join(backup_dir, "orig_obb_meta.bin")
    info_path = os.path.join(backup_dir, "orig_obb_info.txt")
    if os.path.exists(meta_path) and os.path.exists(info_path):
        print(f"Original OBB tail backup already exists in {backup_dir}")
        return

    total_size = int(run_adb(adb, device, "shell", f"stat -c %s {obb_remote}").strip())
    tail_len = 4096
    tail_start = total_size - tail_len
    tail = run_adb(
        adb, device, "exec-out",
        f"dd if={obb_remote} bs=1 skip={tail_start} count={tail_len} 2>/dev/null",
        binary=True,
    )
    assert len(tail) == tail_len
    meta = parse_eocd(tail, total_size, tail_start)
    if ZIP_ENTRY_NAME.encode("utf-8") in meta["orig_tail_from_cd"]:
        raise RuntimeError(
            "Target OBB already contains pakchunk0-Android_ETC2_P.pak, and no original backup was found."
        )

    open(meta_path, "wb").write(meta["orig_tail_from_cd"])
    with open(info_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"orig_total_size={meta['orig_total_size']}\n")
        f.write(f"cd_offset={meta['cd_offset']}\n")
        f.write(f"cd_size={meta['cd_size']}\n")
        f.write(f"total_entries={meta['total_entries']}\n")
    print(f"Saved original OBB tail backup to {backup_dir} (orig_size={meta['orig_total_size']})")


def install_patch(adb: str, device: str, pak_path: str, obb_remote: str, backup_dir: str):
    payload = open(pak_path, "rb").read()
    backup_obb_tail(adb, device, obb_remote, backup_dir)

    meta_path = os.path.join(backup_dir, "orig_obb_meta.bin")
    info_path = os.path.join(backup_dir, "orig_obb_info.txt")
    info = dict(line.strip().split("=", 1) for line in open(info_path, encoding="utf-8") if "=" in line)
    info = {k: int(v) for k, v in info.items()}
    orig_tail = open(meta_path, "rb").read()
    orig_cd = orig_tail[: info["cd_size"]]

    blob = build_zip_append_blob(orig_cd, info["total_entries"], info["cd_offset"], ZIP_ENTRY_NAME, payload)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as tf:
        tf.write(blob)
        local_blob = tf.name

    try:
        run_adb(adb, device, "shell", f"am force-stop {PACKAGE_NAME}")
        remote_blob = "/sdcard/Download/_re4vr_zhcn_blob.bin"
        run_adb(adb, device, "push", local_blob, remote_blob)

        cd_off = info["cd_offset"]
        expected_size = cd_off + len(blob)
        cmd = f"truncate -s {cd_off} {obb_remote} && cat {remote_blob} >> {obb_remote} && rm -f {remote_blob} && stat -c %s {obb_remote}"
        out = run_adb(adb, device, "shell", cmd).strip()
        actual_size = int(out.splitlines()[-1].strip())
        assert actual_size == expected_size, f"Size mismatch: {actual_size} != {expected_size}"

        remote_sha1 = run_adb(
            adb, device, "shell",
            f"unzip -p {obb_remote} {ZIP_ENTRY_NAME} | sha1sum"
        ).strip().split()[0].lower()
        local_sha1 = hashlib.sha1(payload).hexdigest().lower()
        assert remote_sha1 == local_sha1, f"SHA-1 mismatch: remote={remote_sha1} local={local_sha1}"

        print(f"Installed {ZIP_ENTRY_NAME} ({len(payload)} bytes, SHA-1={local_sha1}) into {obb_remote}")
    finally:
        if os.path.exists(local_blob):
            os.remove(local_blob)


def rollback_patch(adb: str, device: str, obb_remote: str, backup_dir: str):
    meta_path = os.path.join(backup_dir, "orig_obb_meta.bin")
    info_path = os.path.join(backup_dir, "orig_obb_info.txt")
    if not (os.path.exists(meta_path) and os.path.exists(info_path)):
        raise FileNotFoundError(f"Backup files not found in {backup_dir}")
    info = dict(line.strip().split("=", 1) for line in open(info_path, encoding="utf-8") if "=" in line)
    info = {k: int(v) for k, v in info.items()}

    run_adb(adb, device, "shell", f"am force-stop {PACKAGE_NAME}")
    remote_orig = "/sdcard/Download/_re4vr_orig_tail.bin"
    run_adb(adb, device, "push", meta_path, remote_orig)
    cd_off = info["cd_offset"]
    cmd = f"truncate -s {cd_off} {obb_remote} && cat {remote_orig} >> {obb_remote} && rm -f {remote_orig} && stat -c %s {obb_remote}"
    out = run_adb(adb, device, "shell", cmd).strip()
    actual_size = int(out.splitlines()[-1].strip())
    assert actual_size == info["orig_total_size"], f"Rollback size mismatch: {actual_size} != {info['orig_total_size']}"
    print(f"Rolled back {obb_remote} to exact original size ({actual_size} bytes).")


def selftest():
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "test.obb")
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("VR4/Content/Paks/pakchunk0-Android_ETC2.pak", b"BASE" * 200)
            zf.writestr("VR4/Content/Paks/pakchunk9optional-Android_ETC2.pak", b"OPT" * 100)
        orig = open(zp, "rb").read()
        meta = parse_eocd(orig, len(orig), 0)
        orig_cd = orig[meta["cd_offset"] : meta["eocd_offset"]]
        payload = b"ZH_CN_PATCH_DATA" * 40
        blob = build_zip_append_blob(orig_cd, meta["total_entries"], meta["cd_offset"], ZIP_ENTRY_NAME, payload)
        with open(zp, "r+b") as f:
            f.seek(meta["cd_offset"])
            f.write(blob)
            f.truncate()
        with zipfile.ZipFile(zp, "r") as zf:
            assert zf.testzip() is None
            assert zf.read(ZIP_ENTRY_NAME) == payload
        with open(zp, "r+b") as f:
            f.seek(meta["cd_offset"])
            f.write(meta["orig_tail_from_cd"])
            f.truncate(meta["orig_total_size"])
        assert open(zp, "rb").read() == orig
    print("Self-test PASSED (ZIP32 in-place append and bit-exact rollback).")


def main():
    parser = argparse.ArgumentParser(description="Deploy or roll back RE4 VR zh-CN patch on Meta Quest via ADB.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--backup", action="store_true", help="Back up original OBB ZIP Central Directory.")
    group.add_argument("--install", action="store_true", help="Append zh-CN patch pak into Quest OBB.")
    group.add_argument("--rollback", action="store_true", help="Restore original OBB byte-for-byte.")
    group.add_argument("--selftest", action="store_true", help="Run local ZIP append/rollback self-test.")
    parser.add_argument("--device", default=None, help="ADB device serial or <ip>:<port>.")
    parser.add_argument("--adb", default=None, help="Explicit path to adb executable.")
    parser.add_argument("--pak", default=DEFAULT_PAK, help="Path to pakchunk0-Android_ETC2_P.pak.")
    parser.add_argument("--obb", default=DEFAULT_OBB_REMOTE, help="Remote OBB path on Quest.")
    parser.add_argument("--backup-dir", default=DEFAULT_BACKUP_DIR, help="Directory for OBB tail backup.")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return

    adb = resolve_adb(args.adb)
    device = resolve_device(adb, args.device)
    if args.backup:
        backup_obb_tail(adb, device, args.obb, args.backup_dir)
    elif args.install:
        install_patch(adb, device, args.pak, args.obb, args.backup_dir)
    elif args.rollback:
        rollback_patch(adb, device, args.obb, args.backup_dir)


if __name__ == "__main__":
    main()
