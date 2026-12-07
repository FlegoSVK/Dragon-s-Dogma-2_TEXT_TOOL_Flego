#!/usr/bin/env python3
"""Dragon's Dogma 2 (RE Engine) — Slovak Localization & Font Repair Tool.

Two-phase automatic workflow:
  1st run (if ORIGINAL.TXT or PREKLAD.TXT is missing):
    - Auto-locates Dragon's Dogma 2 on any drive (Registry / Steam / multi-drive / prompt).
    - Scans all base, patch, and DLC .pak archives (including unknown future DLCs via
      magic-byte GMSG scanning).
    - Audits all 5 Latin/UI .oft.1 (FBFO) fonts, repairs francr.oft.1 (18/40 -> 40/40
      SK+CZ glyphs), and renders PREKLAD_DATA/font_preview_sk.png.
    - Extracts, deduplicates, and categorizes all human-translatable English strings
      into ORIGINAL.TXT and PREKLAD.TXT (UTF-8 without BOM), plus
      PREKLAD_DATA/unification_groups.txt and PREKLAD_DATA/extract_report.json.
      If PREKLAD_DATA/translation_memory.json exists (e.g. after a new DLC), known
      translations are automatically pre-filled into PREKLAD.TXT.

  2nd+ run (when both ORIGINAL.TXT and PREKLAD.TXT exist):
    - Validates line counts, runs tag/placeholder QA checks (qa_warnings.txt), and
      performs smart wrapper/case unification (unification_report.txt).
    - Updates PREKLAD_DATA/translation_memory.json.
    - Rebuilds all translated .msg.24 files directly from live game .pak archives.
    - Repairs francr.oft.1 -> 40/40 SK+CZ and updates font_preview_sk.png.
    - Backs up any pre-existing game files and installs REFramework hook (dinput8.dll),
      smart-merged re2_fw_config.txt (LooseFileLoader_Enabled=true), natives/stm/...,
      and (if unknown-hash DLC .msg files exist) pak_mods/re_chunk_000.pak.patch_999.pak.
    - Builds two ready-to-share community ZIP packages in DIST/:
        1. DIST/DragonsDogma2_SK_Preklad.zip (standalone installer + dinput8.dll)
        2. DIST/DragonsDogma2_SK_Preklad_FLUFFY_MOD.zip (Fluffy Mod Manager format)
"""

from __future__ import annotations

import argparse
import copy
import datetime
import io
import json
import os
import pathlib
import re
import shutil
import struct
import sys
import uuid
import winreg
import zipfile
import zlib
from collections import Counter
from compression import zstd
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables._g_l_y_f import Glyph as TTGlyph
except ImportError:
    TTFont = None
    TTGlyph = None

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APP_TITLE = "Dragon's Dogma 2 — TEXT TOOL (SK Lokalizačný nástroj | Flego)"
APP_VERSION = "1.0"
STEAM_APP_ID = "2054970"

SLOVAK_CHARS = "áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ"
CZECH_EXTRA_CHARS = "ěĚřŘůŮ"
ALL_SK_CZ_CHARS = SLOVAK_CHARS + CZECH_EXTRA_CHARS  # 40 chars

# RSA-1024 key used by Capcom RE Engine KPKA PAK archives
PAK_MOD = int.from_bytes(
    bytes.fromhex(
        "7D0BF8C17C23FD3BD47516D23321D81071F97CD13493BA7726FCAB2CEEDAD91C"
        "89E7297BDD8AAE5039B6016D21895DA5A13EA2C08C93133665EBE8DF06176796"
        "062BAC23ED8CB78B90ADEA71C440449D1C7BBAC4B62DD6D24B62D626FC742007"
        "ECE3599AE6AFB9A8358BE0E8D3CD4565B091C4951BF3231EC671CF3E352D6BE300"
    ),
    "little",
    signed=True,
)
PAK_EXP = int.from_bytes(bytes.fromhex("01000100"), "little", signed=True)

# ResourceCipher RSA-256 key (fallback if an entry carries wEncryptionType 1..4)
RES_MOD = int.from_bytes(
    bytes.fromhex("13D79C8988914810D7AA78AEF859DF7D3C43A0D0BB3677B5F05C02AF65D8770300"),
    "little",
    signed=True,
)
RES_EXP = int.from_bytes(
    bytes.fromhex("C0C2771F5B346A01C7D4D7852E422B3B163A171316EA833030DF3FF42593200100"),
    "little",
    signed=True,
)

# RE Engine .msg CFB-XOR string-pool key
MSG_CRYPT_KEY = bytes(
    [0xCF, 0xCE, 0xFB, 0xF8, 0xEC, 0x0A, 0x33, 0x66, 0x93, 0xA9, 0x1D, 0x93, 0x50, 0x39, 0x5F, 0x09]
)

# RE Engine .oft.1 (FBFO) 64-bit ROR XOR key
FBFO_KEY64 = 0xAE6E39B58A355F45

# UI / Latin fonts in DD2 (tower_elf / tower_elf2 are fictional Elvish scripts - never touch)
UI_LATIN_FONTS = [
    ("natives/stm/gui/ui01/font/galant normal.oft.1", "Galant Normal (hlavný UI / dialógy)"),
    ("natives/stm/gui/ui01/font/galant thin bold.oft.1", "Galant Thin Bold (tučný UI / nadpisy)"),
    ("natives/stm/gui/ui01/font/francr.oft.1", "Franco Normal (menu / podtitulky / štítky)"),
    ("natives/stm/gui/ui01/font/elephant wide bold.oft.1", "Elephant Wide Bold (ozdobné nadpisy)"),
    ("natives/stm/gui/ui01/font/bo-udreiminpr6n-medium.oft.1", "UDReiminPro Medium (systémový fallback)"),
]
FRANCR_PATH = "natives/stm/gui/ui01/font/francr.oft.1"

UI_PRIORITY_PREFIXES = [
    ("natives/stm/message/ui/", 0),
    ("natives/stm/message/dev1term/", 1),
    ("natives/stm/appdata/extracontents/", 2),
    ("natives/stm/message/questlog/", 3),
    ("natives/stm/message/quest/", 4),
    ("natives/stm/message/cutscene/", 5),
    ("natives/stm/message/pawn/", 6),
    ("natives/stm/message/npc/", 7),
    ("natives/stm/message/enemy/", 8),
    ("natives/stm/message/gimmick/", 9),
    ("natives/stm/message/network/", 10),
]

TAG_STRIP_RE = re.compile(r"<[^>]+>|\{[0-9]+\}")
QA_TOKEN_RE = re.compile(r"<[^>]+>|\{[0-9]+\}")
WRAPPER_TAG_RE = re.compile(r"^((?:<(?:COLOR|SIZE)[^>]*>)+)(.*?)((?:</(?:COLOR|SIZE)>)+)$", re.DOTALL)
ESCAPE_DECODE_RE = re.compile(r"\\(\\|n|r)")

VERSION_LANG_COUNT = {
    12: 23,
    0x2022033D: 27,
    14: 28,
    15: 30,
    0x0100010C: 33,
    0x0300010E: 33,
    0x0400010F: 33,
    17: 32,
    20: 33,
    0x20220626: 33,
    22: 33,
    23: 33,
    24: 33,
}

DEFAULT_RE2_FW_CONFIG = """\
FaultyFileDetector_Enabled=true
FaultyFileDetector_MaxRecentFiles=100
IntegrityCheckBypass_LoadPakDirectory=true
LooseFileLoader_DisableTextureCache=false
LooseFileLoader_Enabled=true
LooseFileLoader_LogAccessedFiles=false
LooseFileLoader_LogLooseFiles=false
REFrameworkConfig_MenuOpen=false
REFrameworkConfig_RememberMenuState=true
"""


# ---------------------------------------------------------------------------
# Resource & Console Helpers
# ---------------------------------------------------------------------------


def get_bundle_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return pathlib.Path(sys._MEIPASS)
    return pathlib.Path(__file__).resolve().parent


def get_default_work_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent


def load_bundled_asset(rel_path: str) -> bytes:
    p = get_bundle_dir() / rel_path
    if not p.exists():
        p = get_default_work_dir() / rel_path
    if not p.exists():
        raise FileNotFoundError(f"Chýba vstavaný asset: {rel_path}")
    return p.read_bytes()


def maybe_pause(no_pause: bool) -> None:
    if no_pause:
        return
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nStlačte Enter pre ukončenie...")
        except EOFError:
            pass


def log_step(msg: str) -> None:
    print(f"[*] {msg}", flush=True)


def log_ok(msg: str) -> None:
    print(f"[OK] {msg}", flush=True)


def log_warn(msg: str) -> None:
    print(f"[!] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Hashing (MurmurHash3-32 & xxHash32/64)
# ---------------------------------------------------------------------------


def mmh3_32(data: bytes, seed: int = 0xFFFFFFFF) -> int:
    """Compute unsigned 32-bit MurmurHash3 matching RE Engine."""
    c1, c2 = 0xCC9E2D51, 0x1B873593
    h1 = seed & 0xFFFFFFFF
    length = len(data)
    nblocks = length // 4
    for i in range(nblocks):
        k1 = struct.unpack_from("<I", data, i * 4)[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF

    tail = data[nblocks * 4 :]
    k1 = 0
    if len(tail) == 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1

    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
    h1 ^= h1 >> 16
    return h1


def path_hash64(path: str) -> int:
    """Compute RE Engine 64-bit PAK entry hash: (upper32 << 32) | lower32."""
    norm = path.replace("\\", "/")
    lo = mmh3_32(norm.lower().encode("utf-16-le"), 0xFFFFFFFF)
    hi = mmh3_32(norm.upper().encode("utf-16-le"), 0xFFFFFFFF)
    return (hi << 32) | lo


def _rotl32(x: int, r: int) -> int:
    return ((x << r) | (x >> (32 - r))) & 0xFFFFFFFF


def _rotl64(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & 0xFFFFFFFFFFFFFFFF


def xxhash32(data: bytes, seed: int = 0) -> int:
    p1, p2, p3, p4, p5 = 0x9E3779B1, 0x85EBCA77, 0xC2B2AE3D, 0x27D4EB2F, 0x165667B1
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + p1 + p2) & 0xFFFFFFFF
        v2 = (seed + p2) & 0xFFFFFFFF
        v3 = seed & 0xFFFFFFFF
        v4 = (seed - p1) & 0xFFFFFFFF
        while i <= n - 16:
            k1, k2, k3, k4 = struct.unpack_from("<IIII", data, i)
            v1 = (_rotl32((v1 + k1 * p2) & 0xFFFFFFFF, 13) * p1) & 0xFFFFFFFF
            v2 = (_rotl32((v2 + k2 * p2) & 0xFFFFFFFF, 13) * p1) & 0xFFFFFFFF
            v3 = (_rotl32((v3 + k3 * p2) & 0xFFFFFFFF, 13) * p1) & 0xFFFFFFFF
            v4 = (_rotl32((v4 + k4 * p2) & 0xFFFFFFFF, 13) * p1) & 0xFFFFFFFF
            i += 16
        h = (_rotl32(v1, 1) + _rotl32(v2, 7) + _rotl32(v3, 12) + _rotl32(v4, 18)) & 0xFFFFFFFF
    else:
        h = (seed + p5) & 0xFFFFFFFF
    h = (h + n) & 0xFFFFFFFF
    while i <= n - 4:
        k = struct.unpack_from("<I", data, i)[0]
        h = (_rotl32((h + k * p3) & 0xFFFFFFFF, 17) * p4) & 0xFFFFFFFF
        i += 4
    while i < n:
        h = (_rotl32((h + data[i] * p5) & 0xFFFFFFFF, 11) * p1) & 0xFFFFFFFF
        i += 1
    h ^= h >> 15
    h = (h * p2) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * p3) & 0xFFFFFFFF
    h ^= h >> 16
    return h


def xxhash64(data: bytes, seed: int = 0) -> int:
    p1 = 0x9E3779B185EBCA87
    p2 = 0xC2B2AE3D27D4EB4F
    p3 = 0x165667B19E3779F9
    p4 = 0x85EBCA77C2B2AE63
    p5 = 0x27D4EB2F165667C5
    m = 0xFFFFFFFFFFFFFFFF
    n = len(data)
    i = 0

    def round64(acc: int, inp: int) -> int:
        acc = (acc + inp * p2) & m
        acc = _rotl64(acc, 31)
        return (acc * p1) & m

    def merge_round(acc: int, val: int) -> int:
        val = round64(0, val)
        acc ^= val
        return (acc * p1 + p4) & m

    if n >= 32:
        v1 = (seed + p1 + p2) & m
        v2 = (seed + p2) & m
        v3 = seed & m
        v4 = (seed - p1) & m
        while i <= n - 32:
            k1, k2, k3, k4 = struct.unpack_from("<QQQQ", data, i)
            v1 = round64(v1, k1)
            v2 = round64(v2, k2)
            v3 = round64(v3, k3)
            v4 = round64(v4, k4)
            i += 32
        h = (_rotl64(v1, 1) + _rotl64(v2, 7) + _rotl64(v3, 12) + _rotl64(v4, 18)) & m
        h = merge_round(h, v1)
        h = merge_round(h, v2)
        h = merge_round(h, v3)
        h = merge_round(h, v4)
    else:
        h = (seed + p5) & m

    h = (h + n) & m
    while i <= n - 8:
        k = round64(0, struct.unpack_from("<Q", data, i)[0])
        h ^= k
        h = (_rotl64(h, 27) * p1 + p4) & m
        i += 8
    while i <= n - 4:
        k = struct.unpack_from("<I", data, i)[0]
        h ^= (k * p1) & m
        h = (_rotl64(h, 23) * p2 + p3) & m
        i += 4
    while i < n:
        h ^= (data[i] * p5) & m
        h = (_rotl64(h, 11) * p1) & m
        i += 1
    h ^= h >> 33
    h = (h * p2) & m
    h ^= h >> 29
    h = (h * p3) & m
    h ^= h >> 32
    return h


def pak_data_checksum(data: bytes) -> int:
    """Compute RE Engine KPKA v4 entry checksum matching REE.Packer."""
    h64 = xxhash64(data, 0xFFFFFFFF)
    h32 = xxhash32(struct.pack("<Q", h64), 0xFFFFFFFF)
    return ((h64 << 32) | h32) & 0xFFFFFFFFFFFFFFFF


# ---------------------------------------------------------------------------
# Flexible Game Path Resolution (Multi-drive / Registry / Steam / Prompt)
# ---------------------------------------------------------------------------


def is_valid_dd2_dir(path: pathlib.Path) -> bool:
    if not path.is_dir():
        return False
    return (path / "re_chunk_000.pak").is_file() and (
        (path / "DD2.exe").is_file() or (path / "dlc").is_dir()
    )


def _iter_steam_library_dirs() -> List[pathlib.Path]:
    steam_roots: List[pathlib.Path] = []
    for root_hive, subkey, val_name in [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]:
        try:
            with winreg.OpenKey(root_hive, subkey) as k:
                val, _ = winreg.QueryValueEx(k, val_name)
                if val:
                    steam_roots.append(pathlib.Path(val))
        except OSError:
            pass

    libs: List[pathlib.Path] = []
    for root in steam_roots:
        if root.is_dir() and root not in libs:
            libs.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                txt = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                    p = pathlib.Path(m.group(1).replace("\\\\", "\\"))
                    if p.is_dir() and p not in libs:
                        libs.append(p)
            except OSError:
                pass
    return libs


def _find_dd2_in_steam() -> Optional[pathlib.Path]:
    for lib in _iter_steam_library_dirs():
        sa = lib / "steamapps"
        manifest = sa / f"appmanifest_{STEAM_APP_ID}.acf"
        if manifest.is_file():
            try:
                txt = manifest.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"installdir"\s+"([^"]+)"', txt)
                if m:
                    cand = sa / "common" / m.group(1)
                    if is_valid_dd2_dir(cand):
                        return cand
            except OSError:
                pass
        for name in ("Dragons Dogma 2", "Dragon's Dogma 2"):
            cand = sa / "common" / name
            if is_valid_dd2_dir(cand):
                return cand
    return None


def _scan_all_drives_for_dd2() -> Optional[pathlib.Path]:
    rel_candidates = [
        r"Dragons Dogma 2",
        r"Dragon's Dogma 2",
        r"Games\Dragons Dogma 2",
        r"Games\Dragon's Dogma 2",
        r"Hry\Dragons Dogma 2",
        r"Hry\Dragon's Dogma 2",
        r"SteamLibrary\steamapps\common\Dragons Dogma 2",
        r"SteamLibrary\steamapps\common\Dragon's Dogma 2",
        r"Steam\steamapps\common\Dragons Dogma 2",
        r"Program Files (x86)\Steam\steamapps\common\Dragons Dogma 2",
        r"Program Files\Steam\steamapps\common\Dragons Dogma 2",
    ]
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = pathlib.Path(f"{letter}:\\")
        if not drive.exists():
            continue
        for rel in rel_candidates:
            cand = drive / rel
            if is_valid_dd2_dir(cand):
                return cand
    return None


def resolve_game_dir(
    cli_game_dir: Optional[str],
    work_dir: pathlib.Path,
    interactive: bool = True,
) -> pathlib.Path:
    cfg_path = work_dir / "dd2_tool_config.json"

    if cli_game_dir:
        p = pathlib.Path(cli_game_dir).expanduser().resolve()
        if not is_valid_dd2_dir(p):
            raise FileNotFoundError(
                f"Zadaný priečinok hry neobsahuje re_chunk_000.pak: {p}"
            )
        _save_tool_config(cfg_path, p)
        return p

    for cand in (work_dir, work_dir.parent):
        if is_valid_dd2_dir(cand):
            return cand.resolve()

    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            saved = pathlib.Path(cfg.get("game_dir", ""))
            if is_valid_dd2_dir(saved):
                return saved.resolve()
        except Exception:
            pass

    steam_found = _find_dd2_in_steam()
    if steam_found:
        _save_tool_config(cfg_path, steam_found)
        return steam_found.resolve()

    drive_found = _scan_all_drives_for_dd2()
    if drive_found:
        _save_tool_config(cfg_path, drive_found)
        return drive_found.resolve()

    if interactive and sys.stdin and sys.stdin.isatty():
        print("\n[?] Hra Dragon's Dogma 2 nebola automaticky nájdená.")
        print("    Zadajte cestu k hlavnému priečinku hry (kde sa nachádza DD2.exe a re_chunk_000.pak):")
        while True:
            raw = input("    Cesta k hre: ").strip().strip('"').strip("'")
            if not raw:
                raise FileNotFoundError("Cesta k hre nebola zadaná.")
            p = pathlib.Path(raw).expanduser().resolve()
            if is_valid_dd2_dir(p):
                _save_tool_config(cfg_path, p)
                return p
            print(f"    [!] V priečinku '{p}' chýba re_chunk_000.pak. Skúste znova.")

    raise FileNotFoundError(
        "Hra Dragon's Dogma 2 nebola nájdená. Použite parameter --game-dir \"CESTA_K_HRE\"."
    )


def _save_tool_config(cfg_path: pathlib.Path, game_dir: pathlib.Path) -> None:
    try:
        cfg_path.write_text(
            json.dumps({"game_dir": str(game_dir)}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Native RE Engine KPKA .pak Reader & Unencrypted .pak Writer
# ---------------------------------------------------------------------------


def _decrypt_pak_table(raw_table: bytes, enc_key: bytes) -> bytes:
    k_int = pow(int.from_bytes(enc_key, "little"), PAK_EXP, PAK_MOD)
    key = k_int.to_bytes(256, "little")
    period = bytes((i + key[i % 32] * key[i % 29]) & 0xFF for i in range(7424))
    full_pad = (period * (len(raw_table) // 7424 + 1))[: len(raw_table)]
    xored = int.from_bytes(raw_table, "little") ^ int.from_bytes(full_pad, "little")
    return xored.to_bytes(len(raw_table), "little")


def _decrypt_resource_payload(buf: bytes) -> bytes:
    """Fallback RSA-256 ResourceCipher matching REE.Unpacker.ResourceCipher."""
    if len(buf) < 8:
        return buf
    decompressed_len = struct.unpack_from("<q", buf, 0)[0]
    blocks = (len(buf) - 8) // 128
    out = bytearray(decompressed_len + 1)
    pos = 8
    out_off = 0
    for _ in range(blocks):
        a = int.from_bytes(buf[pos : pos + 64], "little")
        b = int.from_bytes(buf[pos + 64 : pos + 128], "little")
        pos += 128
        p = pow(a, RES_EXP, RES_MOD)
        q = b // p if p else 0
        chunk = q.to_bytes((q.bit_length() + 7) // 8 or 1, "little")
        out[out_off : out_off + len(chunk)] = chunk
        out_off += 8
    return bytes(out[:decompressed_len])


class PakEntry:
    __slots__ = ("hash64", "offset", "csize", "dsize", "attr", "checksum", "pak_path")

    def __init__(
        self,
        hash64: int,
        offset: int,
        csize: int,
        dsize: int,
        attr: int,
        checksum: int,
        pak_path: pathlib.Path,
    ) -> None:
        self.hash64 = hash64
        self.offset = offset
        self.csize = csize
        self.dsize = dsize
        self.attr = attr
        self.checksum = checksum
        self.pak_path = pak_path

    @property
    def compression(self) -> int:
        return self.attr & 0xF

    @property
    def encryption(self) -> int:
        return (self.attr & 0xFF0000) >> 16

    @property
    def is_chunked(self) -> bool:
        return self.compression == 0 and self.attr >= 0x1000000


def read_pak_entries(pak_path: pathlib.Path) -> Dict[int, PakEntry]:
    """Read and decrypt entry table from a KPKA v4.0/4.1/4.2 .pak archive."""
    entries: Dict[int, PakEntry] = {}
    with pak_path.open("rb") as f:
        hdr = f.read(16)
        if len(hdr) < 16:
            return entries
        magic, maj, _minv, feat, total, _fp = struct.unpack("<IBBhII", hdr)
        if magic != 0x414B504B or total <= 0:
            return entries
        if maj != 4:
            raise ValueError(f"Nepodporovaná verzia PAK ({maj}) v {pak_path.name}")

        raw = f.read(total * 48)
        if feat in (8, 12, 24, 40, 44, 104):
            if feat == 24:
                f.seek(4, 1)
            elif feat in (12, 44):
                f.seek(9, 1)
            if feat == 104:
                cnt, _ = struct.unpack("<ii", f.read(8))
                f.seek(cnt * 16, 1)
            enc_key = f.read(128)
            raw = _decrypt_pak_table(raw, enc_key)

        for i in range(total):
            lo, hi, off, csz, dsz, attr, csum = struct.unpack_from("<IIqqqqQ", raw, i * 48)
            h64 = (hi << 32) | lo
            entries[h64] = PakEntry(h64, off, csz, dsz, attr, csum, pak_path)
    return entries


def decompress_pak_entry(f, entry: PakEntry) -> bytes:
    if entry.is_chunked:
        raise ValueError("Chunked PAK entries nie sú podporované pre malé lokalizačné súbory.")
    f.seek(entry.offset)
    buf = f.read(entry.csize)
    if 1 <= entry.encryption <= 5:
        buf = _decrypt_resource_payload(buf)
    comp = entry.compression
    if comp == 0:
        return buf
    if comp == 1:
        return zlib.decompress(buf, -zlib.MAX_WBITS)
    if comp == 2:
        return zstd.decompress(buf)
    raise ValueError(f"Neznámy typ kompresie ({comp}) v {entry.pak_path.name}")


def peek_pak_entry_header(f, entry: PakEntry, max_bytes: int = 16) -> bytes:
    if entry.is_chunked or entry.encryption != 0 or entry.csize <= 0:
        return b""
    f.seek(entry.offset)
    buf = f.read(min(entry.csize, 131100))
    comp = entry.compression
    try:
        if comp == 0:
            return buf[:max_bytes]
        if comp == 1:
            return zlib.decompressobj(-zlib.MAX_WBITS).decompress(buf, max_bytes)
        if comp == 2:
            return zstd.ZstdDecompressor().decompress(buf, max_length=max_bytes)
    except Exception:
        return b""
    return b""


def discover_game_paks(game_dir: pathlib.Path) -> List[pathlib.Path]:
    """Return game .pak files in RE Engine override priority order (lowest -> highest)."""
    base_chunks = sorted(
        [
            p
            for p in game_dir.glob("re_chunk_*.pak")
            if ".patch_" not in p.name and ".sub_" not in p.name
        ],
        key=lambda p: p.name.lower(),
    )

    def patch_key(p: pathlib.Path) -> Tuple[str, int]:
        m = re.search(r"\.patch_(\d+)\.pak$", p.name, re.IGNORECASE)
        return (p.name.lower(), int(m.group(1)) if m else 0)

    base_patches = sorted(game_dir.glob("re_chunk_*.pak.patch_*.pak"), key=patch_key)

    dlc_dir = game_dir / "dlc"
    dlc_paks: List[pathlib.Path] = []
    if dlc_dir.is_dir():
        dlc_base = sorted(
            [p for p in dlc_dir.glob("*.pak") if ".patch_" not in p.name],
            key=lambda p: p.name.lower(),
        )
        dlc_patches = sorted(dlc_dir.glob("*.pak.patch_*.pak"), key=patch_key)
        dlc_paks = dlc_base + dlc_patches

    return base_chunks + base_patches + dlc_paks


def write_unencrypted_pak(out_path: pathlib.Path, files_by_hash: Dict[int, bytes]) -> None:
    """Write a KPKA v4.0 unencrypted ZSTD-compressed .pak file (for unknown-hash DLC overrides)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sorted_items = sorted(files_by_hash.items(), key=lambda x: x[0])
    total = len(sorted_items)
    header = struct.pack("<IIII", 0x414B504B, 4, total, 0xDEC0ADDE)
    table_offset = 16
    data_start = 16 + total * 48

    records = bytearray()
    with out_path.open("wb") as f:
        f.write(header)
        f.write(b"\x00" * (total * 48))
        for h64, raw_data in sorted_items:
            off = f.tell()
            comp = zstd.compress(raw_data, level=12)
            attr = 2  # ZSTD, unencrypted
            csum = pak_data_checksum(raw_data)
            f.write(comp)
            lo = h64 & 0xFFFFFFFF
            hi = (h64 >> 32) & 0xFFFFFFFF
            records.extend(
                struct.pack("<IIqqqqQ", lo, hi, off, len(comp), len(raw_data), attr, csum)
            )
        f.seek(table_offset)
        f.write(records)


# ---------------------------------------------------------------------------
# Native RE Engine GMSG (.msg) Parser & Rebuilder
# ---------------------------------------------------------------------------


def _decrypt_msg_pool(raw_bytes: bytes) -> bytes:
    out = bytearray(raw_bytes)
    prev = 0
    key = MSG_CRYPT_KEY
    for i, cur in enumerate(out):
        out[i] = cur ^ prev ^ key[i & 0xF]
        prev = cur
    return bytes(out)


def _encrypt_msg_pool(raw_bytes: bytes) -> bytes:
    out = bytearray(raw_bytes)
    prev = 0
    key = MSG_CRYPT_KEY
    for i, cur in enumerate(out):
        enc = cur ^ prev ^ key[i & 0xF]
        out[i] = enc
        prev = enc
    return bytes(out)


def _msg_is_encrypted(ver: int) -> bool:
    return ver > 12 and ver not in (0x2022033D, 0x0100010C)


def _msg_entry_by_hash(ver: int) -> bool:
    return ver > 15 and ver not in (0x2022033D, 0x0100010C, 0x0300010E, 0x0400010F)


class MsgEntry:
    __slots__ = (
        "version",
        "guid",
        "sound_id",
        "hash_or_index",
        "name",
        "attributes",
        "langs",
        "_name_off",
        "_attr_off",
        "_lang_offs",
        "_name_ph",
        "_attr_ph",
        "_lang_phs",
        "_attrs_ph",
    )

    def __init__(self, version: int) -> None:
        self.version = version
        self.guid: uuid.UUID = uuid.UUID(int=0)
        self.sound_id: int = 0
        self.hash_or_index: int = 0
        self.name: str = ""
        self.attributes: List[object] = []
        self.langs: List[str] = []


class REMsgFile:
    """Lossless reader/writer for Capcom RE Engine .msg (GMSG) files."""

    def __init__(self) -> None:
        self.version: int = 24
        self.languages: List[int] = []
        self.attribute_headers: List[Tuple[int, str]] = []
        self.entries: List[MsgEntry] = []

    @classmethod
    def from_bytes(cls, data: bytes) -> "REMsgFile":
        obj = cls()
        bio = io.BytesIO(data)

        version, magic, _hdr_off, entry_count, attr_count, lang_count = struct.unpack(
            "<I4sQIII", bio.read(28)
        )
        if magic != b"GMSG":
            raise ValueError(f"Neplatná hlavička GMSG: {magic!r}")
        if bio.tell() % 8:
            bio.seek(8 - (bio.tell() % 8), 1)

        data_offset = struct.unpack("<Q", bio.read(8))[0] if _msg_is_encrypted(version) else 0
        _unkn_off, _lang_off, _attr_off, _attr_name_off = struct.unpack("<4Q", bio.read(32))

        entry_offsets = list(struct.unpack(f"<{entry_count}Q", bio.read(entry_count * 8)))
        unkn_data = struct.unpack("<Q", bio.read(8))[0]
        if unkn_data != 0:
            raise ValueError(f"Neočakávané unknData={unkn_data}")

        languages = list(struct.unpack(f"<{lang_count}i", bio.read(lang_count * 4)))
        if bio.tell() % 8:
            bio.seek(8 - (bio.tell() % 8), 1)

        attr_types = list(struct.unpack(f"<{attr_count}i", bio.read(attr_count * 4)))
        if bio.tell() % 8:
            bio.seek(8 - (bio.tell() % 8), 1)

        attr_name_offsets = list(struct.unpack(f"<{attr_count}Q", bio.read(attr_count * 8)))

        entries: List[MsgEntry] = []
        for idx in range(entry_count):
            if bio.tell() != entry_offsets[idx]:
                bio.seek(entry_offsets[idx])
            ent = MsgEntry(version)
            ent.guid = uuid.UUID(bytes_le=bio.read(16))
            ent.sound_id, ent.hash_or_index = struct.unpack("<II", bio.read(8))
            ent._name_off, ent._attr_off = struct.unpack("<QQ", bio.read(16))
            ent._lang_offs = list(struct.unpack(f"<{lang_count}Q", bio.read(lang_count * 8)))
            entries.append(ent)

        for ent in entries:
            if bio.tell() != ent._attr_off:
                bio.seek(ent._attr_off)
            vals: List[object] = []
            for vtype in attr_types:
                if vtype in (-1, 2):
                    vals.append(struct.unpack("<Q", bio.read(8))[0])
                elif vtype == 0:
                    vals.append(struct.unpack("<q", bio.read(8))[0])
                elif vtype == 1:
                    vals.append(struct.unpack("<d", bio.read(8))[0])
                else:
                    raise NotImplementedError(f"Nepodporovaný typ atribútu MSG: {vtype}")
            ent.attributes = vals

        if not _msg_is_encrypted(version):
            data_offset = bio.tell()
        elif bio.tell() != data_offset:
            bio.seek(data_offset)

        raw_pool = bio.read()
        wchar_pool = _decrypt_msg_pool(raw_pool) if _msg_is_encrypted(version) else raw_pool
        text_pool = wchar_pool.decode("utf-16-le")

        str_dict: Dict[int, str] = {}
        start = 0
        for i, ch in enumerate(text_pool):
            if ch == "\x00":
                str_dict[start * 2] = text_pool[start:i]
                start = i + 1

        obj.version = version
        obj.languages = languages
        obj.attribute_headers = [
            (attr_types[i], str_dict[attr_name_offsets[i] - data_offset])
            for i in range(attr_count)
        ]

        for ent in entries:
            ent.name = str_dict[ent._name_off - data_offset]
            ent.langs = [
                str_dict.get(off - data_offset, "!!MsgNotFound!!")
                for off in ent._lang_offs
            ]
            for i, vtype in enumerate(attr_types):
                if vtype in (-1, 2):
                    ent.attributes[i] = str_dict[ent.attributes[i] - data_offset]

        obj.entries = entries
        return obj

    def to_bytes(self) -> bytes:
        out = bytearray()
        entry_count = len(self.entries)
        attr_count = len(self.attribute_headers)
        lang_count = len(self.languages)

        out.extend(
            struct.pack(
                "<I4sQIII",
                self.version,
                b"GMSG",
                16,
                entry_count,
                attr_count,
                lang_count,
            )
        )
        if len(out) % 8:
            out.extend(b"\x00" * (8 - (len(out) % 8)))

        data_off_ph = -1
        if _msg_is_encrypted(self.version):
            data_off_ph = len(out)
            out.extend(struct.pack("<q", -1))

        unkn_ph = len(out)
        out.extend(struct.pack("<q", -1))
        lang_ph = len(out)
        out.extend(struct.pack("<q", -1))
        attr_ph = len(out)
        out.extend(struct.pack("<q", -1))
        attr_name_ph = len(out)
        out.extend(struct.pack("<q", -1))

        entry_offs_ph = []
        for _ in range(entry_count):
            entry_offs_ph.append(len(out))
            out.extend(struct.pack("<q", -1))

        struct.pack_into("<Q", out, unkn_ph, len(out))
        out.extend(struct.pack("<Q", 0))

        struct.pack_into("<Q", out, lang_ph, len(out))
        if lang_count:
            out.extend(struct.pack(f"<{lang_count}i", *self.languages))

        if len(out) % 8:
            out.extend(b"\x00" * (8 - (len(out) % 8)))

        struct.pack_into("<Q", out, attr_ph, len(out))
        if attr_count:
            out.extend(struct.pack(f"<{attr_count}i", *[t for t, _ in self.attribute_headers]))
        if len(out) % 8:
            out.extend(b"\x00" * (8 - (len(out) % 8)))

        struct.pack_into("<Q", out, attr_name_ph, len(out))
        attr_names_ph = []
        for _ in range(attr_count):
            attr_names_ph.append(len(out))
            out.extend(struct.pack("<q", -1))

        for i, ent in enumerate(self.entries):
            struct.pack_into("<Q", out, entry_offs_ph[i], len(out))
            out.extend(struct.pack("<16sII", ent.guid.bytes_le, ent.sound_id, ent.hash_or_index))
            ent._name_ph = len(out)
            out.extend(struct.pack("<q", -1))
            ent._attr_ph = len(out)
            out.extend(struct.pack("<q", -1))
            ent._lang_phs = []
            for _ in range(lang_count):
                ent._lang_phs.append(len(out))
                out.extend(struct.pack("<q", -1))

        for ent in self.entries:
            struct.pack_into("<Q", out, ent._attr_ph, len(out))
            ent._attrs_ph = []
            for j, (vtype, _) in enumerate(self.attribute_headers):
                ent._attrs_ph.append(len(out))
                if vtype in (-1, 2):
                    out.extend(struct.pack("<q", -1))
                elif vtype == 0:
                    out.extend(struct.pack("<q", int(ent.attributes[j])))
                elif vtype == 1:
                    out.extend(struct.pack("<d", float(ent.attributes[j])))

        data_offset = len(out)
        if data_off_ph >= 0:
            struct.pack_into("<Q", out, data_off_ph, data_offset)

        pool_set = set()
        str_attr_idxs = []
        null_attr_idxs = []
        for j, (vtype, aname) in enumerate(self.attribute_headers):
            pool_set.add(aname)
            if vtype == -1:
                pool_set.add("")
                null_attr_idxs.append(j)
            elif vtype == 2:
                str_attr_idxs.append(j)

        for ent in self.entries:
            pool_set.add(ent.name)
            pool_set.update(ent.langs)
            for idx in str_attr_idxs:
                pool_set.add(str(ent.attributes[idx]))

        str_offsets: Dict[str, int] = {}
        pool_parts: List[bytes] = []
        cursor = 0
        for s in sorted(pool_set):
            str_offsets[s] = cursor
            b = (s + "\x00").encode("utf-16-le")
            pool_parts.append(b)
            cursor += len(b)

        wchar_pool = b"".join(pool_parts)
        if _msg_is_encrypted(self.version):
            out.extend(_encrypt_msg_pool(wchar_pool))
        else:
            out.extend(wchar_pool)

        for j, (_, aname) in enumerate(self.attribute_headers):
            struct.pack_into("<Q", out, attr_names_ph[j], str_offsets[aname] + data_offset)

        for ent in self.entries:
            struct.pack_into("<Q", out, ent._name_ph, str_offsets[ent.name] + data_offset)
            for k in range(lang_count):
                struct.pack_into(
                    "<Q", out, ent._lang_phs[k], str_offsets[ent.langs[k]] + data_offset
                )
            for idx in str_attr_idxs:
                struct.pack_into(
                    "<Q",
                    out,
                    ent._attrs_ph[idx],
                    str_offsets[str(ent.attributes[idx])] + data_offset,
                )
            for idx in null_attr_idxs:
                struct.pack_into("<Q", out, ent._attrs_ph[idx], str_offsets[""] + data_offset)

        return bytes(out)

    def english_slot(self) -> int:
        if 1 in self.languages:
            return self.languages.index(1)
        return 1 if len(self.languages) > 1 else 0


# ---------------------------------------------------------------------------
# Text Filtering, Escaping, Deduplication & Unification
# ---------------------------------------------------------------------------


def is_translatable(text: str) -> bool:
    if not text or not text.strip():
        return False
    stripped = TAG_STRIP_RE.sub("", text).strip()
    if not stripped:
        return False
    return any(ch.isalpha() for ch in stripped)


def encode_line(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def decode_line(line: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        ch = m.group(1)
        if ch == "\\":
            return "\\"
        if ch == "n":
            return "\r\n"
        return "\r"

    return ESCAPE_DECODE_RE.sub(_repl, line)


def msg_category_rank(rel_path: str) -> Tuple[int, str]:
    low = rel_path.lower()
    for prefix, rank in UI_PRIORITY_PREFIXES:
        if low.startswith(prefix):
            return (rank, low)
    if low.startswith("__unknown_dlc/"):
        return (50, low)
    return (20, low)


def strip_outer_wrappers(text: str) -> Tuple[str, str, str]:
    """Return (prefix_tags, inner_text, suffix_tags) if wrapped in <COLOR>/<SIZE>."""
    m = WRAPPER_TAG_RE.match(text)
    if m:
        return m.group(1), m.group(2), m.group(3)
    return "", text, ""


def apply_unification_and_qa(
    orig_lines: List[str],
    trans_lines: List[str],
    auto_unify: bool = True,
    glossary_path: Optional[pathlib.Path] = None,
) -> Tuple[List[str], List[str], List[str]]:
    """Apply smart unification and return (final_trans_lines, unification_notes, qa_warnings)."""
    final = list(trans_lines)
    unify_notes: List[str] = []
    qa_warnings: List[str] = []

    # 1. Exact translated lookup & case-folded lookup
    exact_translated: Dict[str, str] = {}
    lower_translated: Dict[str, set] = {}
    for orig, tr in zip(orig_lines, final):
        if tr != orig and tr.strip():
            exact_translated.setdefault(orig, tr)
            lower_translated.setdefault(orig.strip().lower(), set()).add(tr)

    # 2. Smart wrapper & uppercase propagation for untranslated lines
    auto_wrapped = 0
    auto_cased = 0
    if auto_unify:
        for idx, (orig, tr) in enumerate(zip(orig_lines, final)):
            if tr != orig:
                continue
            pre, inner, suf = strip_outer_wrappers(orig)
            if pre and inner in exact_translated:
                final[idx] = f"{pre}{exact_translated[inner]}{suf}"
                auto_wrapped += 1
                if len(unify_notes) < 200:
                    unify_notes.append(
                        f"[WRAPPER] Riadok {idx + 1}: {orig} -> {final[idx]}"
                    )
                continue
            if orig.isupper() and len(orig) >= 3:
                for cand in (orig.lower(), orig.title()):
                    if cand in exact_translated:
                        final[idx] = exact_translated[cand].upper()
                        auto_cased += 1
                        if len(unify_notes) < 200:
                            unify_notes.append(
                                f"[UPPERCASE] Riadok {idx + 1}: {orig} -> {final[idx]}"
                            )
                        break

    # 3. Preserve leading/trailing whitespace if original had it and translation lost it
    ws_fixed = 0
    for idx, (orig, tr) in enumerate(zip(orig_lines, final)):
        if tr == orig or not tr.strip():
            continue
        lead = orig[: len(orig) - len(orig.lstrip(" "))]
        trail = orig[len(orig.rstrip(" ")) :]
        cur = tr
        if lead and not cur.startswith(" "):
            cur = lead + cur
        if trail and not cur.endswith(" "):
            cur = cur + trail
        if cur != tr:
            final[idx] = cur
            ws_fixed += 1

    # 4. Report case-insensitive inconsistent translations (advisory)
    inconsistent_groups = 0
    for norm, variants in sorted(lower_translated.items()):
        norm_variants = {v.strip().lower() for v in variants}
        if len(norm_variants) > 1 and len(norm) >= 3:
            inconsistent_groups += 1
            if inconsistent_groups <= 150:
                unify_notes.append(
                    f"[ROZDIEL] '{norm}' -> {', '.join(sorted(variants)[:4])}"
                )

    unify_summary = [
        f"Automaticky zjednotené obalené tagy (<COLOR>/<SIZE>): {auto_wrapped}",
        f"Automaticky zjednotené VEĽKÉ PÍSMENÁ: {auto_cased}",
        f"Opravené úvodné/koncové medzery: {ws_fixed}",
        f"Skupiny s rôznym prekladom rovnakého anglického výrazu: {inconsistent_groups}",
        "",
    ]
    unify_notes = unify_summary + unify_notes

    # 5. QA checks: tags, placeholders, empty lines, glossary
    glossary: List[Tuple[str, str]] = []
    if glossary_path and glossary_path.is_file():
        for raw in glossary_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            sep = "\t" if "\t" in line else ("=" if "=" in line else None)
            if sep:
                k, v = line.split(sep, 1)
                if k.strip() and v.strip():
                    glossary.append((k.strip().lower(), v.strip().lower()))

    for idx, (orig, tr) in enumerate(zip(orig_lines, final)):
        if not tr.strip():
            qa_warnings.append(f"[PRÁZDNY RIADOK] Riadok {idx + 1}: pôvodný text = {orig}")
            continue
        if tr == orig:
            continue
        orig_tokens = Counter(QA_TOKEN_RE.findall(orig))
        tr_tokens = Counter(QA_TOKEN_RE.findall(tr))
        if orig_tokens != tr_tokens:
            qa_warnings.append(
                f"[TAGY] Riadok {idx + 1}: pôvodné={dict(orig_tokens)} vs preklad={dict(tr_tokens)} | {tr[:100]}"
            )
        if glossary:
            low_o = orig.lower()
            low_t = tr.lower()
            for en_term, sk_term in glossary:
                if re.search(rf"\b{re.escape(en_term)}\b", low_o) and sk_term[:4] not in low_t:
                    if len(qa_warnings) < 500:
                        qa_warnings.append(
                            f"[SLOVNÍK] Riadok {idx + 1}: '{en_term}' -> očakáva sa '{sk_term}' | {tr[:90]}"
                        )

    return final, unify_notes, qa_warnings


def build_unification_groups_report(unique_lines: Sequence[str]) -> str:
    """Group similar strings (stripped of outer wrappers & lowercased) for translators."""
    groups: Dict[str, List[Tuple[int, str]]] = {}
    for idx, line in enumerate(unique_lines, start=1):
        _, inner, _ = strip_outer_wrappers(line)
        key = inner.strip().lower()
        if len(key) >= 3:
            groups.setdefault(key, []).append((idx, line))

    multi = [(k, items) for k, items in groups.items() if len(items) > 1]
    multi.sort(key=lambda x: (-len(x[1]), x[0]))

    out = [
        f"Skupiny podobných / obalených textov na zjednotenie: {len(multi)}",
        "Tip: Ak preložíte základný výraz (napr. Portcrystal), nástroj pri importe automaticky",
        "     doplní aj nepreložené varianty s <COLOR>/<SIZE> alebo VEĽKÝMI PÍSMENAMI.",
        "=" * 78,
        "",
    ]
    for key, items in multi[:600]:
        out.append(f"[{len(items)}x] {key}")
        for ln_no, full in items[:10]:
            out.append(f"    L{ln_no}: {full}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Path Discovery & Unknown Future DLC Handling
# ---------------------------------------------------------------------------


def load_known_msg_paths(work_dir: pathlib.Path) -> Dict[int, str]:
    raw_zst = load_bundled_asset("assets/dd2_msg_paths.zst")
    lines = zstd.decompress(raw_zst).decode("utf-8").splitlines()
    paths = {ln.strip().replace("\\", "/").lower() for ln in lines if ln.strip()}

    # Extra pattern sweep for future contents_XXXX DLCs up to 0500
    for idx in range(501):
        for kind in ("itemname", "itemdetail"):
            paths.add(
                f"natives/stm/appdata/extracontents/contents_{idx:04d}/{kind}_contents_{idx:04d}.msg.24"
            )

    custom_list = work_dir / "PREKLAD_DATA" / "custom_msg_paths.list"
    if custom_list.is_file():
        for ln in custom_list.read_text(encoding="utf-8", errors="ignore").splitlines():
            ln = ln.strip().replace("\\", "/").lower()
            if ln:
                paths.add(ln)

    return {path_hash64(p): p for p in paths}


def _infer_unknown_msg_path(msg_bytes: bytes, h64: int) -> Optional[str]:
    """Best-effort deterministic path inference from internal GMSG entry names."""
    try:
        m = REMsgFile.from_bytes(msg_bytes)
    except Exception:
        return None
    if not m.entries:
        return None

    candidates: List[str] = []
    first_name = m.entries[0].name
    if m_item := re.match(r"^item_(?:name|detail)_(\d+)$", first_name):
        num = int(m_item.group(1))
        for base in range(max(0, num // 10 - 20), num // 10 + 20):
            for kind in ("itemname", "itemdetail"):
                candidates.append(
                    f"natives/stm/appdata/extracontents/contents_{base:04d}/{kind}_contents_{base:04d}.msg.24"
                )
        candidates.append(
            f"natives/stm/appdata/extracontents/contents_{num:04d}/itemname_contents_{num:04d}.msg.24"
        )
        candidates.append(
            f"natives/stm/appdata/extracontents/contents_{num:04d}/itemdetail_contents_{num:04d}.msg.24"
        )

    if m_cs := re.search(r"_(cs\d{4}[a-z0-9_]*?)_", first_name.lower()):
        cs = m_cs.group(1)
        candidates.append(f"natives/stm/message/cutscene/{cs}.msg.24")
        candidates.append(f"natives/stm/message/cutscene/{cs}_end.msg.24")

    if m_qu := re.match(r"^mes_(qu\d{6})", first_name.lower()):
        qu = m_qu.group(1)
        for folder, suffix in [
            ("quest", ""),
            ("quest", "_end"),
            ("questlog", "_log"),
            ("questlog", "_log_end"),
            ("pawn", ""),
            ("pawn", "_end"),
        ]:
            candidates.append(f"natives/stm/message/{folder}/{qu}{suffix}.msg.24")
            candidates.append(f"natives/stm/message/{folder}/pawntalk_{qu}{suffix}.msg.24")

    for cand in candidates:
        if path_hash64(cand) == h64:
            return cand
    return None


def collect_game_msg_entries(
    game_dir: pathlib.Path,
    work_dir: pathlib.Path,
    deep_scan: bool = False,
) -> Tuple[Dict[int, Tuple[str, PakEntry]], List[pathlib.Path]]:
    """Discover all .msg.24 entries across base, patch, and DLC PAK archives."""
    paks = discover_game_paks(game_dir)
    known_map = load_known_msg_paths(work_dir)

    active_entries: Dict[int, PakEntry] = {}
    pak_tables: List[Tuple[pathlib.Path, Dict[int, PakEntry]]] = []
    for pak in paks:
        tbl = read_pak_entries(pak)
        pak_tables.append((pak, tbl))
        active_entries.update(tbl)

    msg_entries: Dict[int, Tuple[str, PakEntry]] = {}
    for h64, ent in active_entries.items():
        if h64 in known_map:
            msg_entries[h64] = (known_map[h64], ent)

    # Scan DLCs and non-empty patches (plus base chunks if deep_scan) for unknown GMSG files
    scan_targets = [
        (pak, tbl)
        for pak, tbl in pak_tables
        if deep_scan or pak.parent.name.lower() == "dlc" or ".patch_" in pak.name.lower()
    ]

    unknown_discovered: Dict[int, PakEntry] = {}
    for pak, tbl in scan_targets:
        cands = [
            ent
            for h64, ent in tbl.items()
            if h64 not in msg_entries
            and ent.encryption == 0
            and not ent.is_chunked
            and 32 <= ent.dsize <= 20_000_000
        ]
        if not cands:
            continue
        with pak.open("rb") as f:
            for ent in sorted(cands, key=lambda e: e.offset):
                hd = peek_pak_entry_header(f, ent, 16)
                if len(hd) >= 8 and hd[4:8] == b"GMSG":
                    unknown_discovered[ent.hash64] = ent

    if unknown_discovered:
        for h64, ent in unknown_discovered.items():
            # Make sure we use the latest override copy in active_entries
            latest = active_entries.get(h64, ent)
            with latest.pak_path.open("rb") as f:
                raw = decompress_pak_entry(f, latest)
            inferred = _infer_unknown_msg_path(raw, h64)
            rel_path = inferred if inferred else f"__unknown_dlc/{h64:016x}.msg.24"
            msg_entries[h64] = (rel_path, latest)

    return msg_entries, paks


# ---------------------------------------------------------------------------
# FBFO (.oft.1) Font Cipher, Audit, Repair (40/40 SK+CZ) & Preview
# ---------------------------------------------------------------------------


def _ror64(val: int, bits: int) -> int:
    bits &= 63
    return ((val >> bits) | (val << (64 - bits))) & 0xFFFFFFFFFFFFFFFF


def fbfo_decrypt(data: bytes) -> bytes:
    if data[:4] != b"FBFO":
        raise ValueError("Súbor nemá hlavičku FBFO.")
    body = data[4:]
    k = _ror64(FBFO_KEY64, len(body) & 63).to_bytes(8, "little")
    pad = (k * (len(body) // 8 + 1))[: len(body)]
    return (int.from_bytes(body, "little") ^ int.from_bytes(pad, "little")).to_bytes(
        len(body), "little"
    )


def fbfo_encrypt(ttf_bytes: bytes) -> bytes:
    k = _ror64(FBFO_KEY64, len(ttf_bytes) & 63).to_bytes(8, "little")
    pad = (k * (len(ttf_bytes) // 8 + 1))[: len(ttf_bytes)]
    enc = (int.from_bytes(ttf_bytes, "little") ^ int.from_bytes(pad, "little")).to_bytes(
        len(ttf_bytes), "little"
    )
    return b"FBFO" + enc


def _copy_glyph_contours_with_offset(
    src_glyph: "TTGlyph", dx: int = 0, dy: int = 0
) -> Tuple[List[Tuple[int, int]], List[int], List[int]]:
    coords = [(int(round(x + dx)), int(round(y + dy))) for x, y in src_glyph.coordinates]
    end_pts = list(src_glyph.endPtsOfContours)
    flags = list(src_glyph.flags)
    return coords, end_pts, flags


def _extract_contour_slice(
    glyph: "TTGlyph", contour_indices: Sequence[int]
) -> Tuple[List[Tuple[int, int]], List[int], List[int]]:
    coords: List[Tuple[int, int]] = []
    end_pts: List[int] = []
    flags: List[int] = []
    starts = [0] + [ep + 1 for ep in glyph.endPtsOfContours[:-1]]
    for cidx in contour_indices:
        s = starts[cidx]
        e = glyph.endPtsOfContours[cidx] + 1
        coords.extend((int(x), int(y)) for x, y in glyph.coordinates[s:e])
        flags.extend(int(fl) for fl in glyph.flags[s:e])
        end_pts.append(len(coords) - 1)
    return coords, end_pts, flags


def _make_ring_contours(cx: int, cy: int, r_outer: int = 185, r_inner: int = 98) -> Tuple[List[Tuple[int, int]], List[int], List[int]]:
    """Build a quadratic TrueType ring (outer CW + inner CCW) centered at (cx, cy)."""
    # 8-point quadratic circle approximation (4 on-curve, 4 off-curve)
    def circle_pts(r: int, cw: bool) -> Tuple[List[Tuple[int, int]], List[int]]:
        d = int(round(r * 1.0))
        pts = [
            (cx, cy + r),
            (cx + d, cy + d),
            (cx + r, cy),
            (cx + d, cy - d),
            (cx, cy - r),
            (cx - d, cy - d),
            (cx - r, cy),
            (cx - d, cy + d),
        ]
        if not cw:
            pts = [pts[0]] + list(reversed(pts[1:]))
        fl = [1, 0, 1, 0, 1, 0, 1, 0]
        return pts, fl

    oc, ofl = circle_pts(r_outer, cw=True)
    ic, ifl = circle_pts(r_inner, cw=False)
    coords = oc + ic
    flags = ofl + ifl
    end_pts = [len(oc) - 1, len(coords) - 1]
    return coords, end_pts, flags


def _build_combined_glyph(
    parts: Sequence[Tuple[List[Tuple[int, int]], List[int], List[int]]],
    glyf_table,
) -> "TTGlyph":
    from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
    from fontTools.ttLib.tables import ttProgram

    g = TTGlyph()
    all_coords: List[Tuple[int, int]] = []
    all_ends: List[int] = []
    all_flags: List[int] = []
    for coords, end_pts, flags in parts:
        offset = len(all_coords)
        all_coords.extend(coords)
        all_ends.extend(ep + offset for ep in end_pts)
        all_flags.extend(flags)
    g.numberOfContours = len(all_ends)
    g.coordinates = GlyphCoordinates(all_coords)
    g.endPtsOfContours = all_ends
    g.flags = bytearray(all_flags)
    g.program = ttProgram.Program()
    g.program.fromBytecode(b"")
    g.recalcBounds(glyf_table)
    return g


def _contour_bbox(coords: Sequence[Tuple[int, int]]) -> Tuple[int, int, int, int]:
    xs = [x for x, _ in coords]
    ys = [y for _, y in coords]
    return min(xs), min(ys), max(xs), max(ys)


def repair_francr_ttf(ttf_bytes: bytes) -> Tuple[bytes, int]:
    """Patch francr TTF so all 40 SK+CZ characters have glyphs. Returns (ttf_bytes, added_count)."""
    if TTFont is None or TTGlyph is None:
        raise RuntimeError("Knižnica 'fontTools' nie je nainštalovaná.")

    tt = TTFont(io.BytesIO(ttf_bytes))
    cmap = tt.getBestCmap() or {}
    glyf = tt["glyf"]
    hmtx = tt["hmtx"]

    # Check if already complete
    missing_before = [ch for ch in ALL_SK_CZ_CHARS if ord(ch) not in cmap]
    if not missing_before:
        return ttf_bytes, 0

    # Extract acute mark from U+00B4 (acute)
    acute_g = glyf[cmap[0x00B4]]
    acute_coords, acute_ends, acute_flags = _copy_glyph_contours_with_offset(acute_g, 0, 0)

    # Extract caron mark from U+0161 (scaron) contour(s) sitting above lowercase 's' yMax
    s_g = glyf[cmap[ord("s")]]
    s_g.recalcBounds(glyf)
    scaron_g = glyf[cmap[ord("š")]]
    starts = [0] + [ep + 1 for ep in scaron_g.endPtsOfContours[:-1]]
    caron_idxs = []
    for ci in range(scaron_g.numberOfContours):
        seg = scaron_g.coordinates[starts[ci] : scaron_g.endPtsOfContours[ci] + 1]
        if min(y for _, y in seg) > s_g.yMax + 20:
            caron_idxs.append(ci)
    caron_coords, caron_ends, caron_flags = _extract_contour_slice(scaron_g, caron_idxs)

    # Extract palatal hook from U+2019 (quoteright) or U+0027
    q_cp = 0x2019 if 0x2019 in cmap else 0x0027
    q_g = glyf[cmap[q_cp]]
    q_coords, q_ends, q_flags = _copy_glyph_contours_with_offset(q_g, 0, 0)

    # Also measure typical mark gap above x-height ('a' yMax=951 -> acute yMin=991) and cap-height
    a_g = glyf[cmap[ord("a")]]
    a_g.recalcBounds(glyf)
    S_g = glyf[cmap[ord("S")]]
    S_g.recalcBounds(glyf)
    Scaron_g = glyf[cmap[ord("Š")]]
    Scaron_g.recalcBounds(glyf)

    # Caron gap for lowercase vs uppercase
    _, caron_ymin, _, caron_ymax = _contour_bbox(caron_coords)
    caron_cx = (_contour_bbox(caron_coords)[0] + _contour_bbox(caron_coords)[2]) // 2
    acute_cx = (_contour_bbox(acute_coords)[0] + _contour_bbox(acute_coords)[2]) // 2
    acute_ymin = _contour_bbox(acute_coords)[1]
    q_xmin, q_ymin, q_xmax, q_ymax = _contour_bbox(q_coords)

    # Target missing glyphs grouped by diacritic style:
    # (target_char, base_char, mode)
    # modes: 'caron_lc', 'caron_uc', 'acute_lc', 'acute_uc', 'palatal', 'ring_lc', 'ring_uc'
    targets = [
        ("č", "c", "caron_lc"),
        ("ě", "e", "caron_lc"),
        ("ň", "n", "caron_lc"),
        ("ř", "r", "caron_lc"),
        ("ž", "z", "caron_lc"),
        ("Č", "C", "caron_uc"),
        ("Ď", "D", "caron_uc"),
        ("Ě", "E", "caron_uc"),
        ("Ň", "N", "caron_uc"),
        ("Ř", "R", "caron_uc"),
        ("Ť", "T", "caron_uc"),
        ("Ž", "Z", "caron_uc"),
        ("ĺ", "l", "acute_lc"),
        ("ŕ", "r", "acute_lc"),
        ("Ĺ", "L", "acute_uc"),
        ("Ŕ", "R", "acute_uc"),
        ("ď", "d", "palatal"),
        ("ľ", "l", "palatal"),
        ("ť", "t", "palatal"),
        ("Ľ", "L", "palatal"),
        ("ů", "u", "ring_lc"),
        ("Ů", "U", "ring_uc"),
    ]

    added_map: Dict[int, str] = {}
    for tgt_ch, base_ch, mode in targets:
        cp = ord(tgt_ch)
        if cp in cmap:
            continue
        base_name = cmap[ord(base_ch)]
        base_g = glyf[base_name]
        base_g.recalcBounds(glyf)
        base_adv, _ = hmtx[base_name]
        base_coords, base_ends, base_flags = _copy_glyph_contours_with_offset(base_g, 0, 0)
        base_cx = (base_g.xMin + base_g.xMax) // 2

        new_adv = base_adv
        if mode == "caron_lc":
            dx = base_cx - caron_cx
            dy = (base_g.yMax + 65) - caron_ymin
            mark = ([(x + dx, y + dy) for x, y in caron_coords], caron_ends, caron_flags)
        elif mode == "caron_uc":
            dx = base_cx - caron_cx
            dy = (base_g.yMax + 65) - caron_ymin
            mark = ([(x + dx, y + dy) for x, y in caron_coords], caron_ends, caron_flags)
        elif mode == "acute_lc":
            dx = base_cx - acute_cx
            dy = (base_g.yMax + 60) - acute_ymin
            mark = ([(x + dx, y + dy) for x, y in acute_coords], acute_ends, acute_flags)
        elif mode == "acute_uc":
            dx = base_cx - acute_cx
            dy = (base_g.yMax + 60) - acute_ymin
            mark = ([(x + dx, y + dy) for x, y in acute_coords], acute_ends, acute_flags)
        elif mode == "palatal":
            # Place apostrophe-caron neatly to the right of the ascender/stem
            # Scale slightly (0.85) so it matches typographic Slovak ď, ľ, ť, Ľ
            scale = 0.85
            scaled_q = [(int(round((x - q_xmin) * scale)), int(round((y - q_ymin) * scale))) for x, y in q_coords]
            _, _, sq_xmax, sq_ymax = _contour_bbox(scaled_q)
            if tgt_ch in ("ď", "ľ"):
                px = base_g.xMax + 45
                py = base_g.yMax - sq_ymax
                new_adv = max(base_adv, px + sq_xmax + 55)
            elif tgt_ch == "ť":
                px = base_g.xMax - 15
                py = base_g.yMax - int(round(sq_ymax * 0.55))
                new_adv = max(base_adv, px + sq_xmax + 45)
            else:  # Ľ
                px = base_g.xMin + 430
                py = base_g.yMax - sq_ymax + 35
            mark = ([(x + px, y + py) for x, y in scaled_q], q_ends, q_flags)
        elif mode == "ring_lc":
            ring_cy = base_g.yMax + 235
            mark = _make_ring_contours(base_cx, ring_cy, r_outer=180, r_inner=92)
        elif mode == "ring_uc":
            ring_cy = base_g.yMax + 235
            mark = _make_ring_contours(base_cx, ring_cy, r_outer=185, r_inner=95)
        else:
            raise ValueError(mode)

        new_name = f"uni{cp:04X}"
        new_glyph = _build_combined_glyph([(base_coords, base_ends, base_flags), mark], glyf)
        glyf[new_name] = new_glyph
        hmtx[new_name] = (new_adv, new_glyph.xMin)
        added_map[cp] = new_name

    # Update ONLY Unicode cmap subtables (never MacRoman 1/0 format 0!)
    for sub in tt["cmap"].tables:
        if sub.isUnicode():
            sub.cmap.update(added_map)

    # Update maxp/hhea/head cleanly by saving to memory
    buf = io.BytesIO()
    tt.save(buf)
    patched_bytes = buf.getvalue()

    verify = TTFont(io.BytesIO(patched_bytes))
    vcmap = verify.getBestCmap() or {}
    still_missing = [ch for ch in ALL_SK_CZ_CHARS if ord(ch) not in vcmap]
    if still_missing:
        raise RuntimeError(
            f"Oprava francr.oft.1 zlyhala — stále chýbajú znaky: {''.join(still_missing)}"
        )

    return patched_bytes, len(added_map)


def extract_and_audit_ui_fonts(
    game_dir: pathlib.Path,
    preview_out: Optional[pathlib.Path] = None,
) -> Tuple[List[Dict[str, object]], bytes]:
    """Audit all 5 UI .oft.1 fonts, repair francr.oft.1 -> 40/40, and optionally render PNG."""
    re_chunk = game_dir / "re_chunk_000.pak"
    tbl = read_pak_entries(re_chunk)

    audit_results: List[Dict[str, object]] = []
    repaired_francr_oft = b""
    preview_fonts: List[Tuple[str, bytes, str]] = []

    with re_chunk.open("rb") as f:
        for rel_path, label in UI_LATIN_FONTS:
            h64 = path_hash64(rel_path)
            if h64 not in tbl:
                audit_results.append({"path": rel_path, "label": label, "found": False})
                continue
            raw_oft = decompress_pak_entry(f, tbl[h64])
            ttf_bytes = fbfo_decrypt(raw_oft)
            tt = TTFont(io.BytesIO(ttf_bytes))
            cmap = tt.getBestCmap() or {}
            present_before = [ch for ch in ALL_SK_CZ_CHARS if ord(ch) in cmap]
            missing_before = [ch for ch in ALL_SK_CZ_CHARS if ord(ch) not in cmap]

            final_ttf = ttf_bytes
            added = 0
            if rel_path == FRANCR_PATH and missing_before:
                final_ttf, added = repair_francr_ttf(ttf_bytes)
                repaired_francr_oft = fbfo_encrypt(final_ttf)
                tt_after = TTFont(io.BytesIO(final_ttf))
                cmap_after = tt_after.getBestCmap() or {}
                present_after = [ch for ch in ALL_SK_CZ_CHARS if ord(ch) in cmap_after]
            else:
                present_after = present_before

            status = (
                f"OPRAVENÝ ({len(present_before)}/40 -> {len(present_after)}/40, +{added})"
                if added
                else f"OK ({len(present_after)}/40)"
            )
            audit_results.append(
                {
                    "path": rel_path,
                    "label": label,
                    "found": True,
                    "before": len(present_before),
                    "after": len(present_after),
                    "added": added,
                    "missing_before": "".join(missing_before),
                    "status": status,
                }
            )
            preview_fonts.append((label, final_ttf, status))

    if preview_out is not None and Image is not None and ImageDraw is not None and ImageFont is not None:
        _render_font_preview_png(preview_fonts, preview_out)

    return audit_results, repaired_francr_oft


def _render_font_preview_png(
    fonts_data: Sequence[Tuple[str, bytes, str]],
    out_path: pathlib.Path,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    width = 1440
    row_h = 155
    height = 110 + len(fonts_data) * row_h
    img = Image.new("RGB", (width, height), (20, 22, 28))
    draw = ImageDraw.Draw(img)

    title_font = ImageFont.load_default()
    for _, fb, _ in fonts_data:
        try:
            title_font = ImageFont.truetype(io.BytesIO(fb), 24)
            break
        except Exception:
            pass

    draw.text(
        (30, 22),
        "Dragon's Dogma 2 — Kontrola a oprava SK + CZ diakritiky vo fontoch (40/40)",
        fill=(242, 208, 120),
        font=title_font,
    )
    draw.line([(30, 72), (width - 30, 72)], fill=(70, 78, 95), width=2)

    y = 92
    sample_1 = "SK+CZ (40/40): áäčďéíĺľňóôŕšťúýž ÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ  |  ěĚřŘůŮ"
    sample_2 = "Veta: Povstalec a jeho Pešiak porazili prastarého draka v kráľovstve Vermund!"

    for label, ttf_bytes, status in fonts_data:
        draw.rectangle([(28, y), (width - 28, y + row_h - 14)], fill=(30, 34, 43), outline=(62, 68, 84))
        try:
            hdr_f = ImageFont.truetype(io.BytesIO(ttf_bytes), 20)
            body_f = ImageFont.truetype(io.BytesIO(ttf_bytes), 25)
        except Exception:
            hdr_f = ImageFont.load_default()
            body_f = ImageFont.load_default()

        draw.text((46, y + 12), f"{label}  —  {status}", fill=(125, 220, 155), font=hdr_f)
        draw.text((46, y + 50), sample_1, fill=(245, 246, 250), font=body_f)
        draw.text((46, y + 92), sample_2, fill=(205, 214, 230), font=body_f)
        y += row_h

    img.save(out_path, format="PNG")


# ---------------------------------------------------------------------------
# Phase 1: Extraction
# ---------------------------------------------------------------------------


def run_extract(
    game_dir: pathlib.Path,
    work_dir: pathlib.Path,
    deep_scan: bool = False,
    update_dlc: bool = False,
) -> None:
    data_dir = work_dir / "PREKLAD_DATA"
    data_dir.mkdir(parents=True, exist_ok=True)

    log_step(f"Priečinok hry: {game_dir}")
    log_step(f"Pracovný priečinok: {work_dir}")

    # 1. Font audit & preview
    log_step("Kontrolujem herné UI fonty (.oft.1 / FBFO) na podporu SK + CZ diakritiky...")
    preview_path = data_dir / "font_preview_sk.png"
    font_audit, _ = extract_and_audit_ui_fonts(game_dir, preview_out=preview_path)
    for item in font_audit:
        if item.get("found"):
            log_ok(f"  {item['label']}: {item['status']}")
        else:
            log_warn(f"  {item['label']}: nenájdený")
    if preview_path.is_file():
        log_ok(f"Náhľad fontov uložený do: {preview_path}")

    # 2. Scan PAKs and collect all .msg.24 files
    log_step("Skenujem základnú hru, patche a všetky DLC archívy (.pak)...")
    msg_entries, paks = collect_game_msg_entries(game_dir, work_dir, deep_scan=deep_scan)
    log_ok(f"Nájdených {len(msg_entries)} .msg.24 súborov naprieč {len(paks)} .pak archívmi.")

    # Group by pak_path for fast sequential file reads, then sort deterministically by category
    by_pak: Dict[pathlib.Path, List[Tuple[str, PakEntry]]] = {}
    for _, (rel_path, ent) in msg_entries.items():
        by_pak.setdefault(ent.pak_path, []).append((rel_path, ent))

    parsed_strings_by_path: Dict[str, List[str]] = {}
    total_raw_entries = 0
    nonempty_en_entries = 0
    empty_files = 0
    unknown_dlc_files: List[str] = []

    for pak, items in by_pak.items():
        with pak.open("rb") as f:
            for rel_path, ent in sorted(items, key=lambda x: x[1].offset):
                raw_msg = decompress_pak_entry(f, ent)
                m = REMsgFile.from_bytes(raw_msg)
                total_raw_entries += len(m.entries)
                if not m.entries:
                    empty_files += 1
                    continue
                en_idx = m.english_slot()
                strings_here: List[str] = []
                for e in m.entries:
                    val = e.langs[en_idx] if en_idx < len(e.langs) else ""
                    if val:
                        nonempty_en_entries += 1
                        if is_translatable(val):
                            strings_here.append(encode_line(val))
                if strings_here:
                    parsed_strings_by_path[rel_path] = strings_here
                    if rel_path.startswith("__unknown_dlc/"):
                        unknown_dlc_files.append(rel_path)

    # Deduplicate in priority category order
    ordered_paths = sorted(parsed_strings_by_path.keys(), key=msg_category_rank)
    unique_lines: List[str] = []
    seen_lines = set()
    for rel_path in ordered_paths:
        for line in parsed_strings_by_path[rel_path]:
            if line not in seen_lines:
                seen_lines.add(line)
                unique_lines.append(line)

    orig_path = work_dir / "ORIGINAL.TXT"
    preklad_path = work_dir / "PREKLAD.TXT"

    # Load translation memory if present (from previous import or existing PREKLAD.TXT)
    tm_path = data_dir / "translation_memory.json"
    tm: Dict[str, str] = {}
    if tm_path.is_file():
        try:
            tm.update(json.loads(tm_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    if update_dlc and orig_path.is_file() and preklad_path.is_file():
        old_o = orig_path.read_text(encoding="utf-8").splitlines()
        old_p = preklad_path.read_text(encoding="utf-8").splitlines()
        if len(old_o) == len(old_p):
            for o_line, p_line in zip(old_o, old_p):
                if p_line != o_line and p_line.strip():
                    tm[o_line] = p_line

    orig_text = "\n".join(unique_lines) + "\n"
    orig_path.write_text(orig_text, encoding="utf-8")

    prefilled = 0
    if tm:
        out_preklad: List[str] = []
        for ln in unique_lines:
            if ln in tm and tm[ln] != ln:
                out_preklad.append(tm[ln])
                prefilled += 1
            else:
                out_preklad.append(ln)
        preklad_path.write_text("\n".join(out_preklad) + "\n", encoding="utf-8")
    else:
        preklad_path.write_text(orig_text, encoding="utf-8")

    # Unification helper report for translators
    groups_txt = build_unification_groups_report(unique_lines)
    (data_dir / "unification_groups.txt").write_text(groups_txt, encoding="utf-8")

    report = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "game_dir": str(game_dir),
        "paks_scanned": [p.name for p in paks],
        "msg_files_total": len(msg_entries),
        "msg_files_with_translatable_text": len(parsed_strings_by_path),
        "msg_files_empty": empty_files,
        "unknown_dlc_msg_files": unknown_dlc_files,
        "total_entries": total_raw_entries,
        "nonempty_english_entries": nonempty_en_entries,
        "unique_translatable_lines": len(unique_lines),
        "prefilled_from_translation_memory": prefilled,
        "fonts": font_audit,
    }
    (data_dir / "extract_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    log_ok(f"ORIGINAL.TXT vytvorený: {len(unique_lines):,} unikátnych riadkov (z {nonempty_en_entries:,} záznamov)")
    if prefilled:
        log_ok(
            f"PREKLAD.TXT aktualizovaný: {prefilled:,} preložených riadkov prenesených z pamäte, "
            f"{len(unique_lines) - prefilled:,} nových/nepreložených."
        )
    else:
        log_ok(f"PREKLAD.TXT vytvorený: {len(unique_lines):,} riadkov pripravených na preklad (UTF-8 bez BOM).")
    if unknown_dlc_files:
        log_warn(f"Detegovaných {len(unknown_dlc_files)} nových DLC .msg súborov bez mena v databáze (zálohované cez hash64).")
    log_ok("Fáza 1 (Extrakcia) úspešne dokončená!")


# ---------------------------------------------------------------------------
# Phase 2: Import, Backup, Installation & Community Distribution Packages
# ---------------------------------------------------------------------------


def merge_re2_fw_config(existing_text: str) -> str:
    """Enable LooseFileLoader & LoadPakDirectory while preserving user's settings."""
    overrides = {
        "LooseFileLoader_Enabled": "true",
        "IntegrityCheckBypass_LoadPakDirectory": "true",
        "REFrameworkConfig_MenuOpen": "false",
        "REFrameworkConfig_RememberMenuState": "true",
    }
    if not existing_text.strip():
        return DEFAULT_RE2_FW_CONFIG

    lines = existing_text.splitlines()
    seen_keys = set()
    new_lines: List[str] = []
    for ln in lines:
        if "=" in ln:
            k, _ = ln.split("=", 1)
            ks = k.strip()
            if ks in overrides:
                new_lines.append(f"{ks}={overrides[ks]}")
                seen_keys.add(ks)
                continue
        new_lines.append(ln)
    for k, v in overrides.items():
        if k not in seen_keys:
            new_lines.append(f"{k}={v}")
    return "\n".join(new_lines) + "\n"


def _backup_once(src: pathlib.Path, backup_root: pathlib.Path, rel: pathlib.Path) -> None:
    if not src.exists():
        return
    dst = backup_root / rel
    if dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _build_community_zips(
    dist_dir: pathlib.Path,
    rebuilt_files: Dict[str, bytes],
    unknown_pak_bytes: Optional[bytes],
    dinput8_bytes: bytes,
    re2_cfg_bytes: bytes,
) -> Tuple[pathlib.Path, pathlib.Path]:
    dist_dir.mkdir(parents=True, exist_ok=True)

    # 1. Standalone Community ZIP (with 1-click installer + uninstaller)
    main_zip = dist_dir / "DragonsDogma2_SK_Preklad.zip"
    install_bat = """@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title Dragon's Dogma 2 - Instalacia slovenskej lokalizacie (Flego)

set "GAME_DIR="
if exist "%~dp0..\\DD2.exe" if exist "%~dp0..\\re_chunk_000.pak" set "GAME_DIR=%~dp0.."

if "%GAME_DIR%"=="" (
    for %%D in (C D E F G H I J K L M N O P Q R S T U V W X Y Z) do (
        if exist "%%D:\\" (
            for %%P in (
                "%%D:\\SteamLibrary\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Program Files (x86)\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Program Files\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Games\\Dragons Dogma 2"
                "%%D:\\Hry\\Dragons Dogma 2"
                "%%D:\\Dragons Dogma 2"
            ) do (
                if "!GAME_DIR!"=="" if exist "%%~fP\\re_chunk_000.pak" set "GAME_DIR=%%~fP"
            )
        )
    )
)

if "%GAME_DIR%"=="" (
    echo [?] Hra Dragon's Dogma 2 nebola automaticky najdena.
    set /p "GAME_DIR=Zadajte cestu k priecinku hry (kde je DD2.exe): "
    set "GAME_DIR=!GAME_DIR:"=!"
)

if not exist "%GAME_DIR%\\re_chunk_000.pak" (
    echo [CHYBA] V priecinku "%GAME_DIR%" sa nenasiel re_chunk_000.pak!
    pause
    exit /b 1
)

echo [*] Najdena hra: "%GAME_DIR%"
set "BAK_DIR=%GAME_DIR%\\_ZALOHA_ORIGINAL_SK"
if not exist "%BAK_DIR%" mkdir "%BAK_DIR%"

if exist "%GAME_DIR%\\dinput8.dll" if not exist "%BAK_DIR%\\dinput8.dll" (
    copy /Y "%GAME_DIR%\\dinput8.dll" "%BAK_DIR%\\dinput8.dll" >nul
)
if exist "%GAME_DIR%\\re2_fw_config.txt" if not exist "%BAK_DIR%\\re2_fw_config.txt" (
    copy /Y "%GAME_DIR%\\re2_fw_config.txt" "%BAK_DIR%\\re2_fw_config.txt" >nul
)

echo [*] Kopirujem subory lokalizacie...
copy /Y "%~dp0dinput8.dll" "%GAME_DIR%\\dinput8.dll" >nul
xcopy "%~dp0natives" "%GAME_DIR%\\natives\\" /E /I /Y /Q >nul
if exist "%~dp0pak_mods" (
    xcopy "%~dp0pak_mods" "%GAME_DIR%\\pak_mods\\" /E /I /Y /Q >nul
)

if exist "%GAME_DIR%\\re2_fw_config.txt" (
    powershell -NoProfile -Command "$p='%GAME_DIR%\\re2_fw_config.txt'; $t=Get-Content -LiteralPath $p -Encoding UTF8; $ov=@{'LooseFileLoader_Enabled'='true';'IntegrityCheckBypass_LoadPakDirectory'='true';'REFrameworkConfig_MenuOpen'='false';'REFrameworkConfig_RememberMenuState'='true'}; $seen=@{}; $out=foreach($l in $t){if($l -match '^([^=]+)='){ $k=$matches[1].Trim(); if($ov.ContainsKey($k)){$seen[$k]=1; $k+'='+$ov[$k]} else {$l} } else {$l}}; foreach($k in $ov.Keys){if(-not $seen.ContainsKey($k)){$out+=$k+'='+$ov[$k]}}; Set-Content -LiteralPath $p -Value $out -Encoding UTF8"
) else (
    copy /Y "%~dp0re2_fw_config.txt" "%GAME_DIR%\\re2_fw_config.txt" >nul
)

echo.
echo [OK] Slovenska lokalizacia pre Dragon's Dogma 2 bola uspesne nainstalovana!
echo      V hre majte nastaveny jazyk: English (anglictina).
echo      Na odinstalovanie pouzite ODINSTALACIA_SK.bat (mozete ho spustit z tohto priecinka).
echo.
pause
"""

    uninstall_bat = """@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title Dragon's Dogma 2 - Odinstalacia slovenskej lokalizacie (Flego)

set "GAME_DIR="
if exist "%~dp0..\\DD2.exe" if exist "%~dp0..\\re_chunk_000.pak" set "GAME_DIR=%~dp0.."

if "%GAME_DIR%"=="" (
    for %%D in (C D E F G H I J K L M N O P Q R S T U V W X Y Z) do (
        if exist "%%D:\\" (
            for %%P in (
                "%%D:\\SteamLibrary\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Program Files (x86)\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Program Files\\Steam\\steamapps\\common\\Dragons Dogma 2"
                "%%D:\\Games\\Dragons Dogma 2"
                "%%D:\\Hry\\Dragons Dogma 2"
                "%%D:\\Dragons Dogma 2"
            ) do (
                if "!GAME_DIR!"=="" if exist "%%~fP\\re_chunk_000.pak" set "GAME_DIR=%%~fP"
            )
        )
    )
)

if "%GAME_DIR%"=="" (
    set /p "GAME_DIR=Zadajte cestu k priecinku hry (kde je DD2.exe): "
    set "GAME_DIR=!GAME_DIR:"=!"
)

if not exist "%GAME_DIR%\\re_chunk_000.pak" (
    echo [CHYBA] V priecinku "%GAME_DIR%" sa nenasiel re_chunk_000.pak!
    pause
    exit /b 1
)

set "BAK_DIR=%GAME_DIR%\\_ZALOHA_ORIGINAL_SK"
if exist "%BAK_DIR%\\dinput8.dll" (
    move /Y "%BAK_DIR%\\dinput8.dll" "%GAME_DIR%\\dinput8.dll" >nul
) else (
    if exist "%GAME_DIR%\\dinput8.dll" del /Q "%GAME_DIR%\\dinput8.dll"
)

if exist "%BAK_DIR%\\re2_fw_config.txt" (
    move /Y "%BAK_DIR%\\re2_fw_config.txt" "%GAME_DIR%\\re2_fw_config.txt" >nul
) else (
    if exist "%GAME_DIR%\\re2_fw_config.txt" del /Q "%GAME_DIR%\\re2_fw_config.txt"
)

if exist "%GAME_DIR%\\natives\\stm\\message" rmdir /S /Q "%GAME_DIR%\\natives\\stm\\message"
if exist "%GAME_DIR%\\natives\\stm\\appdata\\extracontents" rmdir /S /Q "%GAME_DIR%\\natives\\stm\\appdata\\extracontents"
if exist "%GAME_DIR%\\natives\\stm\\gui\\ui01\\font\\francr.oft.1" del /Q "%GAME_DIR%\\natives\\stm\\gui\\ui01\\font\\francr.oft.1"
if exist "%GAME_DIR%\\pak_mods\\re_chunk_000.pak.patch_999.pak" del /Q "%GAME_DIR%\\pak_mods\\re_chunk_000.pak.patch_999.pak"

echo [OK] Slovenska lokalizacia bola odinstalovana.
pause
"""

    readme_sk = """Dragon's Dogma 2 — Slovenská lokalizácia (Flego)
=================================================

Automatická inštalácia:
  1. Rozbaľte celý tento archív do ľubovoľného dočasného priečinka.
  2. Spustite súbor INSTALACIA_SK.bat (automaticky nájde hru na ľubovoľnom disku).
  3. V hre nastavte jazyk textov na English (Angličtina).

Ručná inštalácia:
  - Skopírujte dinput8.dll, re2_fw_config.txt a priečinok natives\\ (prípadne pak_mods\\)
    priamo do hlavného priečinka hry (vedľa DD2.exe).

Obsahuje:
  - Kompletné slovenské texty (základná hra + všetky DLC).
  - Opravený font francr.oft.1 (40/40 slovenských a českých znakov s diakritikou).
  - Predkonfigurovaný REFramework (dinput8.dll + LooseFileLoader_Enabled=true).
"""

    with zipfile.ZipFile(main_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("dinput8.dll", dinput8_bytes)
        zf.writestr("re2_fw_config.txt", re2_cfg_bytes)
        zf.writestr("INSTALACIA_SK.bat", install_bat.replace("\n", "\r\n").encode("utf-8"))
        zf.writestr("ODINSTALACIA_SK.bat", uninstall_bat.replace("\n", "\r\n").encode("utf-8"))
        zf.writestr("PRECITAJ_MA_SK.txt", readme_sk.replace("\n", "\r\n").encode("utf-8"))
        for rel_path, payload in sorted(rebuilt_files.items()):
            zf.writestr(rel_path, payload)
        if unknown_pak_bytes is not None:
            zf.writestr("pak_mods/re_chunk_000.pak.patch_999.pak", unknown_pak_bytes)

    # 2. Fluffy Mod Manager ZIP
    fluffy_zip = dist_dir / "DragonsDogma2_SK_Preklad_FLUFFY_MOD.zip"
    modinfo = (
        "name=Dragon's Dogma 2 - Slovenska lokalizacia (Flego)\n"
        f"version={APP_VERSION}\n"
        "author=Flego\n"
        "description=Kompletna slovenska lokalizacia (texty + opravene SK/CZ fonty) pre Dragon's Dogma 2.\n"
        "category=Translations\n"
    )
    readme_fluffy = (
        "Fluffy Mod Manager balíček:\n"
        "1. Skopírujte tento .zip do Fluffy Mod Manager -> Games/DD2/Mods/ a aktivujte mod.\n"
        "2. Uistite sa, že máte v priečinku hry REFramework (dinput8.dll) s zapnutým LooseFileLoader.\n"
    )
    with zipfile.ZipFile(fluffy_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("modinfo.ini", modinfo.encode("utf-8"))
        zf.writestr("PRECITAJ_MA_FLUFFY_SK.txt", readme_fluffy.replace("\n", "\r\n").encode("utf-8"))
        for rel_path, payload in sorted(rebuilt_files.items()):
            zf.writestr(rel_path, payload)

    return main_zip, fluffy_zip


def run_import(
    game_dir: pathlib.Path,
    work_dir: pathlib.Path,
    out_dir: Optional[pathlib.Path] = None,
    auto_unify: bool = True,
    deep_scan: bool = False,
    keep_dinput8: bool = False,
    unify_only: bool = False,
) -> None:
    data_dir = work_dir / "PREKLAD_DATA"
    data_dir.mkdir(parents=True, exist_ok=True)
    orig_path = work_dir / "ORIGINAL.TXT"
    preklad_path = work_dir / "PREKLAD.TXT"

    if not orig_path.is_file() or not preklad_path.is_file():
        raise FileNotFoundError(
            "Chýba ORIGINAL.TXT alebo PREKLAD.TXT. Najprv spustite 1. fázu (extrakciu)."
        )

    orig_lines = orig_path.read_text(encoding="utf-8-sig").splitlines()
    trans_lines = preklad_path.read_text(encoding="utf-8-sig").splitlines()
    if len(orig_lines) != len(trans_lines):
        raise ValueError(
            f"Počet riadkov v ORIGINAL.TXT ({len(orig_lines)}) a PREKLAD.TXT ({len(trans_lines)}) nesedí!\n"
            "Nepridávajte ani nemažte riadky v PREKLAD.TXT."
        )

    glossary_cand = work_dir / "slovnik.txt"
    if not glossary_cand.is_file():
        glossary_cand = data_dir / "slovnik.txt"

    log_step("Kontrolujem riadky, tagy a vykonávam zjednotenie textov...")
    final_lines, unify_notes, qa_warnings = apply_unification_and_qa(
        orig_lines,
        trans_lines,
        auto_unify=auto_unify,
        glossary_path=glossary_cand if glossary_cand.is_file() else None,
    )

    (data_dir / "unification_report.txt").write_text(
        "\n".join(unify_notes) + "\n", encoding="utf-8"
    )
    (data_dir / "qa_warnings.txt").write_text(
        ("\n".join(qa_warnings) + "\n") if qa_warnings else "Žiadne QA varovania.\n",
        encoding="utf-8",
    )

    if unify_only:
        preklad_path.write_text("\n".join(final_lines) + "\n", encoding="utf-8")
        log_ok(f"PREKLAD.TXT zjednotený ({len(final_lines):,} riadkov). Pozrite PREKLAD_DATA\\unification_report.txt")
        return

    # Save translation memory for future DLC updates
    tm_path = data_dir / "translation_memory.json"
    tm: Dict[str, str] = {}
    if tm_path.is_file():
        try:
            tm.update(json.loads(tm_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    translated_count = 0
    trans_map: Dict[str, str] = {}
    for o_ln, t_ln in zip(orig_lines, final_lines):
        if t_ln != o_ln and t_ln.strip():
            decoded_tr = decode_line(t_ln)
            trans_map[o_ln] = decoded_tr
            tm[o_ln] = t_ln
            translated_count += 1
    tm_path.write_text(json.dumps(tm, ensure_ascii=False), encoding="utf-8")
    log_ok(
        f"Aktívnych preložených riadkov: {translated_count:,} / {len(orig_lines):,} "
        f"(QA varovaní: {len(qa_warnings)})"
    )

    # Audit & repair francr.oft.1
    log_step("Opravujem font francr.oft.1 (FBFO) na plnú podporu 40/40 SK+CZ znakov...")
    preview_path = data_dir / "font_preview_sk.png"
    font_audit, repaired_francr_oft = extract_and_audit_ui_fonts(
        game_dir, preview_out=preview_path
    )
    for item in font_audit:
        if item.get("found"):
            log_ok(f"  {item['label']}: {item['status']}")

    # Rebuild .msg.24 files from live game .pak archives
    log_step("Načítavam originálne .msg.24 súbory a aplikujem preklad...")
    msg_entries, _ = collect_game_msg_entries(game_dir, work_dir, deep_scan=deep_scan)
    by_pak: Dict[pathlib.Path, List[Tuple[int, str, PakEntry]]] = {}
    for h64, (rel_path, ent) in msg_entries.items():
        by_pak.setdefault(ent.pak_path, []).append((h64, rel_path, ent))

    rebuilt_natives: Dict[str, bytes] = {}
    unknown_msg_by_hash: Dict[int, bytes] = {}
    replaced_entries_total = 0
    modified_files_count = 0

    for pak, items in by_pak.items():
        with pak.open("rb") as f:
            for h64, rel_path, ent in sorted(items, key=lambda x: x[2].offset):
                raw_msg = decompress_pak_entry(f, ent)
                m = REMsgFile.from_bytes(raw_msg)
                if not m.entries:
                    continue
                en_idx = m.english_slot()
                changed_here = 0
                for e in m.entries:
                    val = e.langs[en_idx] if en_idx < len(e.langs) else ""
                    if val and is_translatable(val):
                        key = encode_line(val)
                        if key in trans_map:
                            e.langs[en_idx] = trans_map[key]
                            changed_here += 1
                if changed_here > 0:
                    modified_files_count += 1
                    replaced_entries_total += changed_here
                # Always emit all non-empty .msg.24 files so the community package is complete
                out_bytes = m.to_bytes()
                if rel_path.startswith("__unknown_dlc/"):
                    unknown_msg_by_hash[h64] = out_bytes
                else:
                    rebuilt_natives[rel_path] = out_bytes

    if repaired_francr_oft:
        rebuilt_natives[FRANCR_PATH] = repaired_francr_oft

    log_ok(
        f"Prekompilovaných {len(rebuilt_natives) + len(unknown_msg_by_hash)} súborov "
        f"(zmenených súborov: {modified_files_count}, nahradených záznamov: {replaced_entries_total:,})."
    )

    unknown_pak_bytes: Optional[bytes] = None
    if unknown_msg_by_hash:
        tmp_pak = data_dir / "_tmp_unknown_dlc.pak"
        write_unencrypted_pak(tmp_pak, unknown_msg_by_hash)
        unknown_pak_bytes = tmp_pak.read_bytes()
        tmp_pak.unlink(missing_ok=True)
        log_ok(
            f"Zabalených {len(unknown_msg_by_hash)} neznámych DLC .msg súborov do pak_mods/re_chunk_000.pak.patch_999.pak"
        )

    # Install to target directory (game_dir or isolated --out-dir)
    target_dir = out_dir.resolve() if out_dir else game_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    backup_root = data_dir / "backup_game_files"
    dinput8_bytes = zstd.decompress(load_bundled_asset("assets/dinput8.dll.zst"))

    log_step(f"Inštalujem lokalizáciu do cieľového priečinka: {target_dir}")
    installed_paths: List[str] = []

    target_dll = target_dir / "dinput8.dll"
    if not (keep_dinput8 and target_dll.is_file()):
        _backup_once(target_dll, backup_root, pathlib.Path("dinput8.dll"))
        target_dll.write_bytes(dinput8_bytes)
        installed_paths.append("dinput8.dll")

    target_cfg = target_dir / "re2_fw_config.txt"
    _backup_once(target_cfg, backup_root, pathlib.Path("re2_fw_config.txt"))
    existing_cfg_text = target_cfg.read_text(encoding="utf-8", errors="ignore") if target_cfg.is_file() else ""
    merged_cfg_text = merge_re2_fw_config(existing_cfg_text)
    target_cfg.write_text(merged_cfg_text, encoding="utf-8")
    installed_paths.append("re2_fw_config.txt")

    for rel_str, payload in rebuilt_natives.items():
        rel_p = pathlib.Path(rel_str)
        dst = target_dir / rel_p
        _backup_once(dst, backup_root, rel_p)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(payload)
        installed_paths.append(rel_str)

    if unknown_pak_bytes is not None:
        rel_pak = pathlib.Path("pak_mods/re_chunk_000.pak.patch_999.pak")
        dst_pak = target_dir / rel_pak
        _backup_once(dst_pak, backup_root, rel_pak)
        dst_pak.parent.mkdir(parents=True, exist_ok=True)
        dst_pak.write_bytes(unknown_pak_bytes)
        installed_paths.append("pak_mods/re_chunk_000.pak.patch_999.pak")

    manifest = {
        "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "target_dir": str(target_dir),
        "files": installed_paths,
    }
    (data_dir / "installed_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Community distribution ZIPs always use clean default re2_fw_config.txt
    log_step("Vytváram komunitné balíčky na zdieľanie v DIST\\...")
    main_zip, fluffy_zip = _build_community_zips(
        work_dir / "DIST",
        rebuilt_natives,
        unknown_pak_bytes,
        dinput8_bytes,
        DEFAULT_RE2_FW_CONFIG.encode("utf-8"),
    )

    log_ok(f"Inštalácia dokončená ({len(installed_paths)} súborov zapísaných do {target_dir}).")
    log_ok(f"Komunitný balíček 1: {main_zip} ({main_zip.stat().st_size / (1024*1024):.2f} MB)")
    log_ok(f"Komunitný balíček 2: {fluffy_zip} ({fluffy_zip.stat().st_size / (1024*1024):.2f} MB)")


# ---------------------------------------------------------------------------
# Restore Original Game Files
# ---------------------------------------------------------------------------


def run_restore(game_dir: pathlib.Path, work_dir: pathlib.Path, out_dir: Optional[pathlib.Path] = None) -> None:
    data_dir = work_dir / "PREKLAD_DATA"
    manifest_path = data_dir / "installed_manifest.json"
    backup_root = data_dir / "backup_game_files"

    target_dir = out_dir.resolve() if out_dir else game_dir
    files: List[str] = []
    if manifest_path.is_file():
        try:
            m = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not out_dir and m.get("target_dir"):
                target_dir = pathlib.Path(m["target_dir"])
            files = list(m.get("files", []))
        except Exception:
            pass

    log_step(f"Obnovujem pôvodný stav priečinka: {target_dir}")
    removed = 0
    restored = 0

    for rel_str in files:
        rel_p = pathlib.Path(rel_str)
        dst = target_dir / rel_p
        bak = backup_root / rel_p
        if bak.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(bak), str(dst))
            restored += 1
        elif dst.is_file():
            dst.unlink()
            removed += 1

    # Also clean empty tool directories if inside target_dir/natives
    for sub in ("natives/stm/message", "natives/stm/appdata/extracontents"):
        p = target_dir / sub
        if p.is_dir():
            for dp, _, fns in os.walk(p, topdown=False):
                if not fns and not os.listdir(dp):
                    try:
                        pathlib.Path(dp).rmdir()
                    except OSError:
                        pass

    for folder in ("natives/stm/gui/ui01/font", "natives/stm/gui/ui01", "natives/stm/gui", "natives/stm/appdata", "natives/stm", "natives", "pak_mods"):
        p = target_dir / folder
        if p.is_dir() and not any(p.iterdir()):
            try:
                p.rmdir()
            except OSError:
                pass

    log_ok(f"Obnova dokončená: obnovených zo zálohy={restored}, odstránených={removed}.")


# ---------------------------------------------------------------------------
# Self-Test (Non-destructive verification)
# ---------------------------------------------------------------------------


def run_self_test(game_dir: pathlib.Path, work_dir: pathlib.Path) -> None:
    log_step("Spúšťam nedeštruktívny self-test...")

    # 1. Bundled assets check
    dll = zstd.decompress(load_bundled_asset("assets/dinput8.dll.zst"))
    assert dll[:2] == b"MZ" and len(dll) > 10_000_000, "Neplatný dinput8.dll.zst"
    known_map = load_known_msg_paths(work_dir)
    assert len(known_map) > 1500, "Neplatná databáza ciest dd2_msg_paths.zst"
    log_ok(f"1/5 Vstavané assety OK (dinput8.dll={len(dll):,} B, ciest={len(known_map):,}).")

    # 2. PAK decryption across base + all DLCs
    msg_entries, paks = collect_game_msg_entries(game_dir, work_dir, deep_scan=False)
    assert len(msg_entries) >= 1000, f"Príliš málo .msg.24 súborov: {len(msg_entries)}"
    log_ok(f"2/5 PAK dešifrovanie OK ({len(paks)} archívov, {len(msg_entries)} .msg.24 súborov).")

    # 3. Lossless .msg.24 round-trip across ALL found .msg.24 files
    by_pak: Dict[pathlib.Path, List[Tuple[str, PakEntry]]] = {}
    for _, (rel, ent) in msg_entries.items():
        by_pak.setdefault(ent.pak_path, []).append((rel, ent))

    tested = 0
    for pak, items in by_pak.items():
        with pak.open("rb") as f:
            for rel, ent in sorted(items, key=lambda x: x[1].offset):
                raw = decompress_pak_entry(f, ent)
                m1 = REMsgFile.from_bytes(raw)
                rebuilt = m1.to_bytes()
                m2 = REMsgFile.from_bytes(rebuilt)
                assert len(m1.entries) == len(m2.entries), f"Nesedí počet záznamov v {rel}"
                for e1, e2 in zip(m1.entries, m2.entries):
                    assert e1.name == e2.name and e1.langs == e2.langs, f"Nesedí obsah v {rel}"
                tested += 1
    log_ok(f"3/5 Lossless .msg.24 round-trip OK ({tested}/{tested} súborov).")

    # 4. FBFO font cipher + francr.oft.1 40/40 glyph repair check
    audit, rep_francr = extract_and_audit_ui_fonts(game_dir, preview_out=None)
    assert rep_francr[:4] == b"FBFO", "Chýba FBFO hlavička po oprave francr.oft.1"
    dec = fbfo_decrypt(rep_francr)
    tt = TTFont(io.BytesIO(dec))
    cmap = tt.getBestCmap() or {}
    missing = [c for c in ALL_SK_CZ_CHARS if ord(c) not in cmap]
    assert not missing, f"Chýbajúce SK+CZ znaky v francr.oft.1: {missing}"
    log_ok(f"4/5 FBFO font cipher & francr.oft.1 40/40 SK+CZ oprava OK ({len(audit)} auditovaných fontov).")

    # 5. Unencrypted KPKA v4.0 PAK build & read round-trip
    tmp_pak = work_dir / "_selftest_tmp.pak"
    try:
        sample_h = path_hash64("natives/stm/test/selftest.msg.24")
        sample_payload = b"GMSG_SELFTEST_" + ("Ľščťžýáíéôäňďĺŕ".encode("utf-8"))
        write_unencrypted_pak(tmp_pak, {sample_h: sample_payload})
        tbl = read_pak_entries(tmp_pak)
        assert sample_h in tbl
        with tmp_pak.open("rb") as f:
            got = decompress_pak_entry(f, tbl[sample_h])
        assert got == sample_payload
    finally:
        tmp_pak.unlink(missing_ok=True)
    log_ok("5/5 KPKA v4.0 unencrypted PAK zápis/čítanie OK.")
    log_ok("SELF-TEST KOMPLETNE ÚSPEŠNÝ!")


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=APP_TITLE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--extract", action="store_true", help="Vynúti fázu 1 (extrakcia ORIGINAL.TXT a PREKLAD.TXT)")
    mode.add_argument("--import", dest="do_import", action="store_true", help="Vynúti fázu 2 (import PREKLAD.TXT a tvorba balíčkov)")
    mode.add_argument("--update-dlc", action="store_true", help="Znova extrahuje texty po update/DLC a prenesie existujúce preklady")
    mode.add_argument("--unify", action="store_true", help="Aplikuje zjednotenie textov priamo na PREKLAD.TXT")
    mode.add_argument("--check-fonts", action="store_true", help="Skontroluje fonty a vygeneruje PREKLAD_DATA\\font_preview_sk.png")
    mode.add_argument("--restore", action="store_true", help="Obnoví pôvodné herné súbory zo zálohy")
    mode.add_argument("--self-test", action="store_true", help="Spustí nedeštruktívny test všetkých formátov")

    p.add_argument("--game-dir", type=str, default=None, help="Cesta k hlavnému priečinku hry Dragon's Dogma 2")
    p.add_argument("--work-dir", type=str, default=None, help="Pracovný priečinok pre ORIGINAL.TXT, PREKLAD.TXT a DIST\\")
    p.add_argument("--out-dir", type=str, default=None, help="Alternatívny výstupný priečinok (pre testovanie bez zásahu do hry)")
    p.add_argument("--deep-scan", action="store_true", help="Skenuje aj celý re_chunk_000.pak na neznáme GMSG súbory")
    p.add_argument("--no-auto-unify", action="store_true", help="Vypne automatické zjednotenie obalených tagov pri importe")
    p.add_argument("--keep-dinput8", action="store_true", help="Neprepisuje existujúci dinput8.dll v cieľovom priečinku")
    p.add_argument("--no-pause", action="store_true", help="Nepozastaví okno po dokončení")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = parse_args(argv)
    work_dir = pathlib.Path(args.work_dir).resolve() if args.work_dir else get_default_work_dir()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir = pathlib.Path(args.out_dir).resolve() if args.out_dir else None

    print("=" * 72)
    print(f"  {APP_TITLE}  v{APP_VERSION}")
    print("=" * 72)

    try:
        game_dir = resolve_game_dir(args.game_dir, work_dir, interactive=not args.no_pause)

        if args.self_test:
            run_self_test(game_dir, work_dir)
        elif args.check_fonts:
            preview = work_dir / "PREKLAD_DATA" / "font_preview_sk.png"
            audit, _ = extract_and_audit_ui_fonts(game_dir, preview_out=preview)
            for item in audit:
                print(f"  - {item.get('label')}: {item.get('status', 'N/A')}")
            if preview.is_file():
                log_ok(f"Náhľad fontov: {preview}")
        elif args.restore:
            run_restore(game_dir, work_dir, out_dir=out_dir)
        elif args.unify:
            run_import(
                game_dir,
                work_dir,
                out_dir=out_dir,
                auto_unify=not args.no_auto_unify,
                deep_scan=args.deep_scan,
                unify_only=True,
            )
        elif args.extract or args.update_dlc:
            run_extract(game_dir, work_dir, deep_scan=args.deep_scan, update_dlc=args.update_dlc)
        elif args.do_import:
            run_import(
                game_dir,
                work_dir,
                out_dir=out_dir,
                auto_unify=not args.no_auto_unify,
                deep_scan=args.deep_scan,
                keep_dinput8=args.keep_dinput8,
            )
        else:
            # Automatic 2-phase dispatch
            orig_exists = (work_dir / "ORIGINAL.TXT").is_file()
            preklad_exists = (work_dir / "PREKLAD.TXT").is_file()
            if not orig_exists or not preklad_exists:
                log_step("Automatický režim: Fáza 1 (Extrakcia textov a kontrola fontov)")
                run_extract(game_dir, work_dir, deep_scan=args.deep_scan, update_dlc=False)
            else:
                log_step("Automatický režim: Fáza 2 (Import prekladu a tvorba komunitných balíčkov)")
                run_import(
                    game_dir,
                    work_dir,
                    out_dir=out_dir,
                    auto_unify=not args.no_auto_unify,
                    deep_scan=args.deep_scan,
                    keep_dinput8=args.keep_dinput8,
                )

    except Exception as exc:
        print(f"\n[CHYBA] {exc}", file=sys.stderr)
        maybe_pause(args.no_pause)
        return 1

    maybe_pause(args.no_pause)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
