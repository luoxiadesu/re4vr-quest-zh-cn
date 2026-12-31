#!/usr/bin/env python3
"""
Build UE4 v2 VR4.locres and UE4 PAK v9 incremental patch (pakchunk0-Android_ETC2_P.pak)
for Resident Evil 4 VR (Meta Quest, com.Armature.VR4 v2.3 / versionCode 203).

Usage:
    python scripts/build_patch.py                  # Build from translations/VR4_zh-CN.json
    python scripts/build_patch.py --from-tsv       # Sync VR4_zh-CN.tsv -> VR4_zh-CN.json, then build
    python scripts/build_patch.py --selftest       # Verify locres & PAK v9 round-trip integrity
"""

import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter

LOCRES_MAGIC = bytes.fromhex("0e147475674a03fc4a15909dc3377f1b")
PAK_MAGIC = 0x5A6F12E1
TARGET_PAK_ENTRY = "VR4/Content/Localization/VR4/en/VR4.locres"

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_fstring(buf: bytes, off: int):
    (length,) = struct.unpack_from("<i", buf, off)
    off += 4
    if length == 0:
        return "", off
    if length > 0:
        return buf[off : off + length - 1].decode("utf-8", errors="replace"), off + length
    nbytes = (-length) * 2
    return buf[off : off + nbytes - 2].decode("utf-16-le", errors="replace"), off + nbytes


def write_fstring(s: str) -> bytes:
    # UE4 FTextLocalizationResource encodes empty strings as length=1 + NUL
    if all(ord(c) < 128 for c in s):
        raw = s.encode("ascii") + b"\x00"
        return struct.pack("<i", len(raw)) + raw
    raw = s.encode("utf-16-le") + b"\x00\x00"
    return struct.pack("<i", -(len(raw) // 2)) + raw


def parse_locres(buf: bytes) -> dict:
    assert buf[:16] == LOCRES_MAGIC, "Invalid .locres magic header"
    version = buf[16]
    assert version == 2, f"Unsupported .locres version: {version}"
    (str_arr_off,) = struct.unpack_from("<q", buf, 17)

    p = str_arr_off
    (str_count,) = struct.unpack_from("<i", buf, p)
    p += 4
    strings = []
    for _ in range(str_count):
        s, p = read_fstring(buf, p)
        (ref_cnt,) = struct.unpack_from("<i", buf, p)
        p += 4
        strings.append((s, ref_cnt))

    p = 25
    (entries_count, ns_count) = struct.unpack_from("<II", buf, p)
    p += 8
    namespaces = []
    for _ in range(ns_count):
        (ns_hash,) = struct.unpack_from("<I", buf, p)
        p += 4
        ns_name, p = read_fstring(buf, p)
        (k_count,) = struct.unpack_from("<I", buf, p)
        p += 4
        keys = []
        for _ in range(k_count):
            (k_hash,) = struct.unpack_from("<I", buf, p)
            p += 4
            k_name, p = read_fstring(buf, p)
            (src_hash, str_idx) = struct.unpack_from("<Ii", buf, p)
            p += 8
            keys.append({
                "key_hash": k_hash,
                "key": k_name,
                "src_hash": src_hash,
                "text": strings[str_idx][0],
            })
        namespaces.append({"ns_hash": ns_hash, "ns": ns_name, "keys": keys})
    return {"version": version, "entries_count": entries_count, "namespaces": namespaces}


def build_locres_from_schema(schema: dict, translations: dict) -> bytes:
    str_to_idx = {}
    str_list = []
    ref_counts = []

    body = bytearray()
    body += struct.pack("<II", schema["entries_count"], len(schema["namespaces"]))

    for ns_obj in schema["namespaces"]:
        ns = ns_obj["ns"]
        body += struct.pack("<I", ns_obj["ns_hash"])
        body += write_fstring(ns)
        body += struct.pack("<I", len(ns_obj["keys"]))
        ns_map = translations.get(ns, {})
        for k_obj in ns_obj["keys"]:
            key = k_obj["key"]
            if key not in ns_map:
                raise KeyError(f"Missing translation for [{ns}] {key}")
            text = ns_map[key]
            if text in str_to_idx:
                idx = str_to_idx[text]
                ref_counts[idx] += 1
            else:
                idx = len(str_list)
                str_to_idx[text] = idx
                str_list.append(text)
                ref_counts.append(1)

            body += struct.pack("<I", k_obj["key_hash"])
            body += write_fstring(key)
            body += struct.pack("<Ii", k_obj["src_hash"], idx)

    str_arr_off = 25 + len(body)
    str_sec = bytearray()
    str_sec += struct.pack("<i", len(str_list))
    for s, rc in zip(str_list, ref_counts):
        str_sec += write_fstring(s)
        str_sec += struct.pack("<i", rc)

    header = LOCRES_MAGIC + struct.pack("<Bq", 2, str_arr_off)
    return bytes(header + body + str_sec)


def build_pak_v9(files_dict: dict, mount_point: str = "../../../") -> bytes:
    data_sec = bytearray()
    records = []

    for rel_path, payload in sorted(files_dict.items()):
        offset = len(data_sec)
        sha1 = hashlib.sha1(payload).digest()
        size = len(payload)
        inline_hdr = struct.pack("<qqqI", 0, size, size, 0) + sha1 + struct.pack("<BI", 0, 0)
        data_sec += inline_hdr + payload
        records.append((rel_path, offset, size, sha1))

    idx_sec = bytearray()
    idx_sec += write_fstring(mount_point)
    idx_sec += struct.pack("<i", len(records))
    for rel_path, offset, size, sha1 in records:
        idx_sec += write_fstring(rel_path)
        idx_sec += struct.pack("<qqqI", offset, size, size, 0) + sha1 + struct.pack("<BI", 0, 0)

    idx_off = len(data_sec)
    idx_size = len(idx_sec)
    idx_hash = hashlib.sha1(idx_sec).digest()

    footer = (
        bytes(16)
        + struct.pack("<BIiqq", 0, PAK_MAGIC, 9, idx_off, idx_size)
        + idx_hash
        + struct.pack("<B", 0)
        + bytes(160)
    )
    assert len(footer) == 222
    return bytes(data_sec + idx_sec + footer)


def verify_pak_v9(pak_bytes: bytes):
    footer = pak_bytes[-222:]
    enc = footer[16]
    magic, ver, idx_off, idx_size = struct.unpack_from("<Iiqq", footer, 17)
    idx_hash = footer[41:61]
    assert enc == 0 and magic == PAK_MAGIC and ver == 9
    idx_raw = pak_bytes[idx_off : idx_off + idx_size]
    assert hashlib.sha1(idx_raw).digest() == idx_hash
    p = 0
    mp, p = read_fstring(idx_raw, p)
    (cnt,) = struct.unpack_from("<i", idx_raw, p)
    p += 4
    files = {}
    for _ in range(cnt):
        fn, p = read_fstring(idx_raw, p)
        off, sz, usz, cm = struct.unpack_from("<qqqI", idx_raw, p)
        p += 28
        sha1 = idx_raw[p : p + 20]
        p += 20
        flags, _ = struct.unpack_from("<BI", idx_raw, p)
        p += 5
        assert cm == 0 and flags == 0
        payload = pak_bytes[off + 53 : off + 53 + sz]
        assert hashlib.sha1(payload).digest() == sha1
        files[fn] = payload
    assert p == len(idx_raw)
    return mp, files


def load_from_tsv(tsv_path: str, schema: dict) -> dict:
    result = {}
    with open(tsv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            ns = row["Namespace"]
            key = row["Key"]
            zh = row["Chinese"].replace("\\r\\n", "\r\n").replace("\\n", "\n").replace("\\t", "\t")
            result.setdefault(ns, {})[key] = zh
    return result


def validate_translations(tsv_path: str, translations: dict):
    if not os.path.exists(tsv_path):
        return
    tag_re = re.compile(r"<[^>]+>")
    brace_key_re = re.compile(r"\{([^{}:]+)(?::[^{}]+)?\}")
    fmt_re = re.compile(r"%[0-9.]*[sdif]")
    errors = []
    with open(tsv_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            ns, key = row["Namespace"], row["Key"]
            en = row["English"].replace("\\r\\n", "\r\n").replace("\\n", "\n").replace("\\t", "\t")
            zh = translations.get(ns, {}).get(key, "")
            if Counter(tag_re.findall(en)) != Counter(tag_re.findall(zh)):
                errors.append(f"[{ns}] {key}: tag mismatch")
            if Counter(brace_key_re.findall(en)) != Counter(brace_key_re.findall(zh)):
                errors.append(f"[{ns}] {key}: placeholder mismatch")
            if Counter(fmt_re.findall(en)) != Counter(fmt_re.findall(zh)):
                errors.append(f"[{ns}] {key}: printf placeholder mismatch")
            if en.count("@") != zh.count("@"):
                errors.append(f"[{ns}] {key}: '@' page-break count mismatch")
            if en.startswith("//") != zh.startswith("//"):
                errors.append(f"[{ns}] {key}: leading '//' prefix mismatch")
    if errors:
        raise ValueError("Validation failed:\n  " + "\n  ".join(errors[:20]))


def main():
    parser = argparse.ArgumentParser(description="Build Resident Evil 4 VR (Quest) zh-CN localization patch.")
    parser.add_argument("--from-tsv", action="store_true", help="Read translations/VR4_zh-CN.tsv and update VR4_zh-CN.json before building.")
    parser.add_argument("--selftest", action="store_true", help="Verify round-trip parsing of release artifacts.")
    args = parser.parse_args()

    schema_path = os.path.join(REPO_ROOT, "data", "locres_schema.json")
    json_path = os.path.join(REPO_ROOT, "translations", "VR4_zh-CN.json")
    tsv_path = os.path.join(REPO_ROOT, "translations", "VR4_zh-CN.tsv")
    release_dir = os.path.join(REPO_ROOT, "release")
    os.makedirs(release_dir, exist_ok=True)

    schema = json.load(open(schema_path, encoding="utf-8"))

    if args.from_tsv:
        translations = load_from_tsv(tsv_path, schema)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(translations, f, ensure_ascii=False, indent=2)
        print(f"Synced {tsv_path} -> {json_path}")
    else:
        translations = json.load(open(json_path, encoding="utf-8"))

    validate_translations(tsv_path, translations)

    locres_bytes = build_locres_from_schema(schema, translations)
    parsed = parse_locres(locres_bytes)
    key_count = sum(len(ns["keys"]) for ns in parsed["namespaces"])
    assert key_count == schema["entries_count"]

    pak_bytes = build_pak_v9({TARGET_PAK_ENTRY: locres_bytes})
    mp, files = verify_pak_v9(pak_bytes)
    assert mp == "../../../" and files[TARGET_PAK_ENTRY] == locres_bytes

    locres_out = os.path.join(release_dir, "VR4.locres")
    pak_out = os.path.join(release_dir, "pakchunk0-Android_ETC2_P.pak")
    open(locres_out, "wb").write(locres_bytes)
    open(pak_out, "wb").write(pak_bytes)

    sums_path = os.path.join(release_dir, "SHA256SUMS.txt")
    with open(sums_path, "w", encoding="utf-8", newline="\n") as f:
        for fn, data in [("VR4.locres", locres_bytes), ("pakchunk0-Android_ETC2_P.pak", pak_bytes)]:
            f.write(f"{hashlib.sha256(data).hexdigest()}  {fn}\n")

    print(f"Built {locres_out} ({len(locres_bytes)} bytes, {key_count} keys)")
    print(f"Built {pak_out} ({len(pak_bytes)} bytes, sha1={hashlib.sha1(pak_bytes).hexdigest()})")
    if args.selftest:
        print("Self-test PASSED.")


if __name__ == "__main__":
    main()
