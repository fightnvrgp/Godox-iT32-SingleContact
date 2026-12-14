#!/usr/bin/env python3
"""Build and verify the Godox iT32 V1.18 Single Contact Mode firmware."""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from patch_it32 import IT32_BASE, patch_it32_main
from patch_x5 import X5_BASE, X5_CONFIGS, patch_all_x5

DEFAULT_STOCK_FW = REPO_ROOT / "stock" / "iT32_V1.18.bin"
DEFAULT_OUT_FW = REPO_ROOT / "iT32_V1.18.bin"
GLYPHS_JSON = SCRIPT_DIR / "glyphs_qm.json"

PAYLOAD_LEN = 0xE1000
TRAILER_MAGIC = bytes.fromhex("aa55669977882233")
STOCK_MD5_HEX = "fb7063e25ebc0803b3a3d6edc4afcdf6"


def decode_thumb_branch(buf: bytes, pc: int, off: int):
    hw1, hw2 = struct.unpack_from("<HH", buf, off)
    if (hw1 & 0xF800) != 0xF000:
        return None, None
    if (hw2 & 0xD000) == 0xD000:
        kind = "BL"
    elif (hw2 & 0xD000) == 0x9000:
        kind = "B.W"
    else:
        return None, None
    s = (hw1 >> 10) & 1
    j1 = (hw2 >> 13) & 1
    j2 = (hw2 >> 11) & 1
    i1 = (~(j1 ^ s)) & 1
    i2 = (~(j2 ^ s)) & 1
    imm = (s << 24) | (i1 << 23) | (i2 << 22) | ((hw1 & 0x3FF) << 12) | ((hw2 & 0x7FF) << 1)
    if s:
        imm -= (1 << 25)
    return kind, (pc + 4 + imm) & 0xFFFFFFFF


def verify_lvgl_fonts(data: bytes):
    def lv_lookup(font_addr, cp):
        cur = font_addr
        hops = 0
        while cur != 0:
            hdr = struct.unpack_from("<IIhhBbbBIII", data, cur - IT32_BASE)
            dsc = struct.unpack_from("<IIIIHH", data, hdr[8] - IT32_BASE)
            bmp_addr, gdsc_addr, cmap_addr, _, _, bf = dsc
            cmap_num = bf & 0x1FF
            bpp = (bf >> 9) & 0xF
            for i in range(cmap_num):
                rstart, rlen, gid0, ulist, gofs, llen, ctype = struct.unpack_from(
                    "<IHHIIHBxxx", data, cmap_addr - IT32_BASE + i * 20
                )
                if rstart <= cp < rstart + rlen:
                    gid = 0
                    if ctype == 2:
                        gid = gid0 + (cp - rstart)
                    elif ctype == 3:
                        offs = struct.unpack_from(f"<{llen}H", data, ulist - IT32_BASE)
                        if (cp - rstart) in offs:
                            gid = gid0 + offs.index(cp - rstart)
                    if gid:
                        bi, adv, w, h, ox, oy = struct.unpack_from(
                            "<IIHHhh", data, gdsc_addr - IT32_BASE + gid * 16
                        )
                        return (hops, cur, gid, w, h, ox, oy, adv, bpp, bmp_addr + bi)
            cur = hdr[9]
            hops += 1
        return None

    r_qm = lv_lookup(0x0808463C, 0xE702)
    assert r_qm is not None and r_qm[0] == 1 and r_qm[3] == 42 and r_qm[4] == 42 and r_qm[8] == 4, f"QM icon failed: {r_qm}"
    r_bar = lv_lookup(0x08088FE4, 0xE701)
    assert r_bar is not None and r_bar[0] == 1 and r_bar[3] == 17 and r_bar[4] == 17 and r_bar[8] == 4, f"Bar icon failed: {r_bar}"
    # Verify Status Bar U+E701 bitmap has crisp 2px solid straight walls (zero outer/inner blur)
    raw_bar = data[r_bar[9] - IT32_BASE: r_bar[9] - IT32_BASE + (17 * 17 + 1) // 2]
    nibs = []
    for b in raw_bar:
        nibs.append(b >> 4)
        nibs.append(b & 0xF)
    row5 = "".join(f"{nibs[5 * 17 + x]:x}" for x in range(17))
    assert row5 == "ff0000000000000ff", f"U+E701 row 5 not crisp integer 2px wall: {row5}"
    row9 = "".join(f"{nibs[9 * 17 + x]:x}" for x in range(17))
    assert row9 == "ff0000fffff0000ff", f"U+E701 row 9 not crisp centered dot: {row9}"
    # Verify main-menu fonts remain 100% stock (fallback == 0)
    for f in [0x080651AC, 0x080679F0, 0x0806AC48, 0x0806FFD0, 0x080747A8, 0x08078024, 0x0808750C]:
        hdr = struct.unpack_from("<IIhhBbbBIII", data, f - IT32_BASE)
        assert hdr[9] == 0, f"Stock font 0x{f:08x} should have fallback==0!"
    print("  [PASS] Both LVGL fallback icon chains verified (QM U+E702 42x42 + crisp pixel-snapped Bar U+E701 17x17) & main-menu fonts 100% stock")


def main():
    parser = argparse.ArgumentParser(description="Build Godox iT32 V1.18 Single Contact Mode firmware.")
    parser.add_argument("--stock", type=Path, default=DEFAULT_STOCK_FW, help="Path to stock Godox iT32 V1.18 firmware binary")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_FW, help="Output path for patched firmware binary")
    args = parser.parse_args()

    if not args.stock.is_file():
        sys.exit(f"ERROR: Stock firmware not found at {args.stock}\nPass --stock /path/to/stock/iT32_V1.18.bin")

    orig = args.stock.read_bytes()
    assert len(orig) == PAYLOAD_LEN + 40, f"Unexpected original size: {len(orig)}"
    orig_md5 = hashlib.md5(orig[:PAYLOAD_LEN]).digest()
    assert orig[PAYLOAD_LEN:PAYLOAD_LEN + 16] == orig_md5, "Original MD5 mismatch!"
    assert orig_md5.hex() == STOCK_MD5_HEX, f"Expected stock iT32 V1.18 MD5 {STOCK_MD5_HEX}, got {orig_md5.hex()}"
    assert orig[PAYLOAD_LEN + 32:PAYLOAD_LEN + 40] == TRAILER_MAGIC, "Original G3 magic mismatch!"

    buf = bytearray(orig)
    print("=== Step 1: Patching iT32_MAIN ===")
    it32_syms, font_map = patch_it32_main(buf, str(GLYPHS_JSON))

    print("\n=== Step 2: Patching all 7 embedded X5 firmwares ===")
    x5_syms = patch_all_x5(buf)

    print("\n=== Step 3: Recomputing Godox G3 MD5 Trailer ===")
    new_md5 = hashlib.md5(buf[:PAYLOAD_LEN]).digest()
    buf[PAYLOAD_LEN:PAYLOAD_LEN + 16] = new_md5
    print(f"  Original MD5: {orig_md5.hex()}")
    print(f"  Patched  MD5: {new_md5.hex()}")
    print(f"  Trailer name: {buf[PAYLOAD_LEN + 16:PAYLOAD_LEN + 30].decode('ascii')} (len={struct.unpack_from('<H', buf, PAYLOAD_LEN + 30)[0]})")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(buf)
    print(f"  Written: {args.out} ({len(buf)} bytes)")

    print("\n=== Step 4: Automated Verification Suite ===")
    final = args.out.read_bytes()
    assert len(final) == 921640 == 0xE1028
    assert hashlib.md5(final[:PAYLOAD_LEN]).digest() == final[PAYLOAD_LEN:PAYLOAD_LEN + 16]
    assert final[PAYLOAD_LEN + 16:PAYLOAD_LEN + 40] == orig[PAYLOAD_LEN + 16:PAYLOAD_LEN + 40]
    print("  [PASS] File size (921,640B) and Godox G3 MD5 trailer verified")

    verify_lvgl_fonts(final)

    it32_checks = [
        (0x0803B3CC, "B.W", it32_syms["hook_qm_refresh_sc"]),
        (0x08015E60, "B.W", it32_syms["hook_qm_click_sc"]),
        (0x0805B2E6, "BL", it32_syms["hook_screen7_add_x5"]),
        (0x080555EA, "BL", it32_syms["hook_screen7_live_update"]),
        (0x0805560A, "BL", it32_syms["hook_screen7_batt_tick"]),
        (0x080560E6, "BL", it32_syms["hook_statusbar_sc_icon"]),
        (0x08059860, "BL", it32_syms["hook_statusbar_realign"]),
        (0x08014878, "B.W", it32_syms["hook_flash_save"]),
        (0x08040A18, "B.W", it32_syms["hook_flash_load"]),
        (0x08015242, "BL", it32_syms["hook_factory_reset"]),
        (0x0802869E, "BL", it32_syms["hook_d0_sc_flag"]),
        (0x08018258, "BL", it32_syms["hook_flash_fire_sc"]),
        (0x08015CC8, "B.W", it32_syms["hook_touch_mode_sc"]),
        (0x08020A80, "B.W", it32_syms["hook_phys_mode_sc"]),
        (0x0801FD6C, "BL", it32_syms["hook_wireless_change_sc"]),
        (0x0802D708, "BL", it32_syms["hook_screen0_sc_guard"]),
        (0x0802D748, "BL", it32_syms["hook_screen2_sc_guard"]),
        (0x08026976, "B.W", it32_syms["hook_rx_mode_ttl_sc"]),
        (0x08016BD2, "BL", 0x08022E94),
        (0x0802321C, "B.W", it32_syms["hook_cc_init_rx"]),
        (0x08027566, "B.W", it32_syms["hook_rf_task_rx"]),
        (0x08031198, "BL", it32_syms["hook_wireless_rx_init"]),
        (0x0803183C, "B.W", 0x08023128),
        (0x08055D72, "BL", it32_syms["hook_rx_watchdog"]),
        (0x08028BBA, "B.W", it32_syms["hook_boot_dock_sync"]),
        (0x0801CA6C, "B.W", it32_syms["hook_boot_detach_sync"]),
    ]
    assert final[0x0801CA64 - IT32_BASE: 0x0801CA66 - IT32_BASE] == b"\x04\x28", "Detach debounce patch mismatch!"
    for addr, ekind, etgt in it32_checks:
        kind, tgt = decode_thumb_branch(final, addr, addr - IT32_BASE)
        assert kind == ekind and tgt == etgt, f"iT32 branch mismatch @ 0x{addr:08x}: {kind} 0x{tgt:08x} != {ekind} 0x{etgt:08x}"

    for bl_addr in [0x0803E07E, 0x0803E086, 0x0803E090, 0x0803E09A, 0x0803E0E0, 0x0803E0E8, 0x0803E0F2, 0x0803E0FC]:
        kind, tgt = decode_thumb_branch(final, bl_addr, bl_addr - IT32_BASE)
        assert kind == "BL" and tgt == 0x08048330, f"lv_group BL mismatch @ 0x{bl_addr:08x}: {kind} 0x{tgt:08x}"

    for saddr in [0x080558F8, 0x0805D330, 0x0806019C, 0x0802BB04, 0x0805CF9C, 0x080204F0, 0x080164D4, 0x080159DA]:
        off = saddr - IT32_BASE
        assert final[off:off + 4] == orig[off:off + 4], f"Stock site @ 0x{saddr:08x} was modified!"
    print(f"  [PASS] All {len(it32_checks)} iT32_MAIN hooks + 8 reordered lv_group BLs verified (main menu 100% stock!)")

    for cfg in X5_CONFIGS:
        name = cfg["name"]
        off, sz = cfg["file_off"], cfg["size"]
        orig_x5 = orig[off:off + sz]
        new_x5 = final[off:off + sz]
        s_orig = sum(orig_x5) & 0xFFFFFFFF
        s_new = sum(new_x5) & 0xFFFFFFFF
        assert s_orig != s_new, f"{name}: 32-bit byte sum unchanged!"
        sy = x5_syms[name]
        bl_checks = [(c, sy["hook_flash_pack"]) for c in cfg["flash_pack_callers"]] + [
            (cfg["flash_unpack_caller"], sy["hook_flash_unpack"]),
            (cfg["app_init_tail_caller"], sy["hook_app_init_tail"]),
            (cfg["sleep_caller"], sy["hook_sleep"]),
            (cfg["parse_d0_caller"], sy["hook_parse_d0"]),
        ]
        for idx, (caller, _) in enumerate(cfg["skip_calls"]):
            bl_checks.append((caller, sy[f"hook_skip_{idx}"]))
        if cfg["pa12_bypass"]:
            bl_checks.append((cfg["pa12_bypass"][0], sy["hook_pa12_bypass"]))
        for addr, etgt in bl_checks:
            kind, tgt = decode_thumb_branch(new_x5, addr, addr - X5_BASE)
            assert kind == "BL" and tgt == etgt, f"{name} BL mismatch @ 0x{addr:08x}"
        assert new_x5[0x5C:0x60] == orig_x5[0x5C:0x60], f"{name}: EXTI4_15 vector should remain stock!"
        pa15_addr, pa15_exp = cfg["pa15_wake_beq"]
        pa15_off = pa15_addr - X5_BASE
        assert struct.unpack_from("<H", orig_x5, pa15_off)[0] == pa15_exp, f"{name}: stock pa15_wake_beq mismatch!"
        imm8 = pa15_exp & 0xFF
        if imm8 >= 128:
            imm8 -= 256
        assert struct.unpack_from("<H", new_x5, pa15_off)[0] == (0xE000 | (imm8 & 0x7FF)), f"{name}: patched pa15_wake_beq mismatch!"
        cave_off = cfg["cave_addr"] - X5_BASE
        assert b"\x00\x3c\x78\xb4" in new_x5[cave_off:], f"{name}: SC Auto-Off 5ms prescaler table [0,60,120,180] missing!"
        slp_s = sy["hook_sleep"] - X5_BASE
        slp_e = sy["hook_parse_d0"] - X5_BASE
        slp_bls = []
        for o in range(slp_s, slp_e - 2, 2):
            k, t = decode_thumb_branch(new_x5, X5_BASE + o, o)
            if k == "BL":
                slp_bls.append(t)
        expected_wake_bls = [
            cfg["sleep_target"],
            cfg["cc_delay"],
            cfg["poll_d0"],
            cfg["cc_gpio_init"],
            cfg["cc_strobe"],
            cfg["cc_delay"],
            cfg["cc_strobe"],
            cfg["scal_fn"],
            sy["sc_apply_if_on"],
        ]
        assert slp_bls == expected_wake_bls, f"{name} hook_sleep wakeup BLs mismatch: {[hex(x) for x in slp_bls]}"
        bs_off = cfg["btn_scan_target"] - X5_BASE
        assert new_x5[bs_off + 0x0E: bs_off + 0x10] == b"\x04\x28", f"{name} ButtonScan stock 25ms mismatch"
        assert new_x5[bs_off + 0x66: bs_off + 0x68] == b"\x32\x28", f"{name} ButtonScan stock 1.25s mismatch"
        for d_addr in cfg["sp_delays"]:
            d_off = d_addr - X5_BASE
            assert new_x5[d_off: d_off + 4] == b"\x9c\x20\x00\x01", f"{name} SP delay mismatch @ 0x{d_addr:08x}"
        print(f"  [PASS] {name:7s}: {len(bl_checks)} BL hooks + AutoOff 5ms sleep sync + stock debounce + 2.65ms RF gap verified | auto-upgrade sum 0x{s_orig:08x} -> 0x{s_new:08x}")

    assert final[0x0DC800:0x0E1000] == orig[0x0DC800:0x0E1000]
    print("  [PASS] X5Cm_2 partition intact (100% byte-for-byte stock transparent AD-E1 21-pin -> 5-pin bridge)")
    print("\nALL VERIFICATION CHECKS PASSED 100%!")


if __name__ == "__main__":
    main()
