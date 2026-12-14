#!/usr/bin/env python3
"""Patch iT32_MAIN (0x0800C000):
- Main menu 100% STOCK (zero index shifting, zero brightness/max-table issues!)
- Pull-down Quick Menu exact 2x4 (8 full-size 145x71 cards, zero extra LVGL allocations):
    Row 0 (Page 2): [Main Menu]  [2.4G]
    Row 1 (Page 2): [Role/TX/RX] [Modeling Lamp]
    Row 2 (Page 1): [Single Contact (repurposed [0xf4])] [Lock]
    Row 3 (Page 1): [Sync]       [Mode]
  * Off-camera (detached, [0x20000a23] != 1): SC click locked out, ON stays pure white (#FFFFFF)
  * Physical dial lv_group focus order updated in-place to match visual row-major layout
- Hotshoe / X5 Info moved into Main Menu -> Device Info (Screen 7, 0x0805b1ac):
    Top: iT32 Model & Version + subtle divider
    Bottom: X5 Model, Version, Battery (outline + green fill + charging bolt) with live refresh
    USB Upgrade button resized/aligned to right blank area (116x42 @ BOTTOM_RIGHT -10,-16)
- Main-screen Status Bar pixel-snapped monochrome white indicator icon (U+E701, 17x17, integer 2px walls)
- Option 1 Mode Logic: ON forces TTL->M, Touch/Physical Mode keys cycle M<->Multi (skip TTL),
  OFF retains current M/Multi; FlashLoad & Wireless transitions enforce non-TTL when SC is ON
- Flash persistence (byte 0x4F bit 7), Factory Reset clear, docked 0xD0 bits 7:5 sync (SC + Auto Off), Flash_Fire safety
- 2.4G RF / CC2500 RX reliability fixes (200ms MARCSTATE watchdog, 160ms detach debounce) + bidirectional Boot Dock-State Auto-Sync
"""
import json
import struct
import sys

from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from asm_util import assemble_thumb, encode_thumb_bl, encode_thumb2_bw

IT32_BASE = 0x0800C000
FONT_CAVE_ADDR = 0x0809C300
CODE_CAVE_ADDR = 0x0809E800
# Custom SRAM map (used directly in Thumb assembly below):
#   0x2000011F: SC_FLAG_RAM
#   0x20001D70: SC_ICON_PTR_RAM
#   0x20001D74: SC_DIV_PTR_RAM
#   0x20001D78: SC_S7_SHADOW_RAM
#   0x20001D7C: RF_WD_CNT_RAM
#   0x20001D7D: SC_BAR_CACHE_RAM


def pack_nibbles_4bpp(nib_hex: str) -> bytes:
    """Pack hex nibble string (1 char per pixel, 0..f) tightly, high nibble first."""
    n = len(nib_hex)
    out = bytearray((n + 1) // 2)
    for i in range(0, n, 2):
        hi = int(nib_hex[i], 16)
        lo = int(nib_hex[i + 1], 16) if (i + 1) < n else 0
        out[i // 2] = (hi << 4) | lo
    return bytes(out)


def build_fallback_fonts(data: bytearray, glyphs_json_path: str, start_addr: int):
    """Append LVGL fallback font blobs (QM icon U+E702 + status bar icon U+E701) and patch parent fallback pointers."""
    gdata = json.load(open(glyphs_json_path, "r"))
    cur = start_addr
    font_map = {}

    for addr_hex in sorted(gdata.keys()):
        parent_addr = int(addr_hex, 16)
        parent_off = parent_addr - IT32_BASE
        get_dsc, get_bmp, lh, bl, subpx, up, ut, pad, dsc_ptr, fb_ptr, user_data = struct.unpack_from(
            "<IIhhBbbBIII", data, parent_off
        )
        assert fb_ptr == 0, f"Font 0x{parent_addr:08x} already has fallback 0x{fb_ptr:08x}!"

        glyphs = sorted(gdata[addr_hex]["glyphs"], key=lambda x: x["cp"])
        assert len(glyphs) >= 1

        # 1. Glyph bitmap blob
        cur = (cur + 3) & ~3
        bmp_addr = cur
        bmp_blob = bytearray()
        glyph_dscs = [struct.pack("<IIHHhh", 0, 0, 0, 0, 0, 0)]  # gid 0 dummy
        for gl in glyphs:
            bi = len(bmp_blob)
            raw = pack_nibbles_4bpp(gl["nibbles"])
            assert len(raw) == (gl["w"] * gl["h"] + 1) // 2
            bmp_blob.extend(raw)
            glyph_dscs.append(struct.pack("<IIHHhh", bi, gl["adv"], gl["w"], gl["h"], gl["ox"], gl["oy"]))

        data[bmp_addr - IT32_BASE: bmp_addr - IT32_BASE + len(bmp_blob)] = bmp_blob
        cur += len(bmp_blob)

        # 2. glyph_dsc table (4-byte aligned)
        cur = (cur + 3) & ~3
        gdsc_addr = cur
        gdsc_blob = b"".join(glyph_dscs)
        data[gdsc_addr - IT32_BASE: gdsc_addr - IT32_BASE + len(gdsc_blob)] = gdsc_blob
        cur += len(gdsc_blob)

        # 3. unicode_list (if multiple sparse glyphs)
        cps = [gl["cp"] for gl in glyphs]
        if len(cps) == 1:
            ulist_addr = 0
            cmap_type = 2  # LV_FONT_FMT_TXT_CMAP_FORMAT0_TINY
            range_start = cps[0]
            range_len = 1
            list_len = 0
        else:
            cur = (cur + 1) & ~1
            ulist_addr = cur
            range_start = cps[0]
            range_len = cps[-1] - cps[0] + 1
            ulist_blob = b"".join(struct.pack("<H", cp - range_start) for cp in cps)
            data[ulist_addr - IT32_BASE: ulist_addr - IT32_BASE + len(ulist_blob)] = ulist_blob
            cur += len(ulist_blob)
            cmap_type = 3  # LV_FONT_FMT_TXT_CMAP_SPARSE_TINY
            list_len = len(cps)

        # 4. cmap struct (20 bytes, 4-byte aligned)
        cur = (cur + 3) & ~3
        cmap_addr = cur
        cmap_blob = struct.pack("<IHHIIHBxxx", range_start, range_len, 1, ulist_addr, 0, list_len, cmap_type)
        data[cmap_addr - IT32_BASE: cmap_addr - IT32_BASE + len(cmap_blob)] = cmap_blob
        cur += len(cmap_blob)

        # 5. lv_font_fmt_txt_dsc_t (20 bytes, 4-byte aligned)
        cur = (cur + 3) & ~3
        fmt_dsc_addr = cur
        fmt_dsc_blob = struct.pack("<IIIIHH", bmp_addr, gdsc_addr, cmap_addr, 0, 0, 0x0801)
        data[fmt_dsc_addr - IT32_BASE: fmt_dsc_addr - IT32_BASE + len(fmt_dsc_blob)] = fmt_dsc_blob
        cur += len(fmt_dsc_blob)

        # 6. lv_font_t (28 bytes, 4-byte aligned)
        cur = (cur + 3) & ~3
        fb_font_addr = cur
        fb_font_blob = struct.pack(
            "<IIhhBbbBIII",
            get_dsc, get_bmp, lh, bl, subpx, up, ut, pad, fmt_dsc_addr, 0, 0
        )
        data[fb_font_addr - IT32_BASE: fb_font_addr - IT32_BASE + len(fb_font_blob)] = fb_font_blob
        cur += len(fb_font_blob)

        # 7. Patch parent font->fallback pointer at parent_addr + 0x14
        struct.pack_into("<I", data, parent_off + 0x14, fb_font_addr)
        font_map[parent_addr] = fb_font_addr

    return cur, font_map


IT32_ASM = r"""
.syntax unified
.thumb

@ ------------------------------------------------------------------
@ Shared Helper: Force TTL(0) -> M(1) when wireless != 3 (TX)
@ Clobbers: r0, r1 (leaf, preserves r2..r12, sp)
@ ------------------------------------------------------------------
.thumb_func
sc_force_manual_if_ttl:
    ldr r0, =0x20000828
    ldrb r0, [r0]
    cmp r0, #3
    beq .Lfm_ret
    ldr r0, =0x20000af9
    ldrb r1, [r0]
    tst r1, #3
    bne .Lfm_ret
    orr r1, r1, #1
    strb r1, [r0]
.Lfm_ret:
    bx lr

@ ------------------------------------------------------------------
@ Shared Helper: Refresh Main-Screen Status Bar SC Icon immediately
@ Validates both sc_icon and Mode_lbl before touching LVGL objects
@ ------------------------------------------------------------------
.thumb_func
sc_update_statusbar_icon:
    push {r4, r5, r6, lr}
    sub sp, #8
    ldr r4, =0x20001d70
    ldr r4, [r4]
    cbz r4, .Lsbi_ret
    mov r0, r4
    bl fn_lv_obj_is_valid
    cbz r0, .Lsbi_ret
    mov r0, r4
    bl fn_lv_obj_get_parent
    mov r6, r0
    ldr r0, =0x20000cb8
    ldr r0, [r0]
    cbz r0, .Lsbi_ret
    bl fn_lv_obj_is_valid
    cbz r0, .Lsbi_ret
    ldr r0, =0x20000cb8
    ldr r0, [r0]
    bl fn_lv_obj_get_parent
    cmp r6, r0
    bne .Lsbi_ret
    ldr r0, =0x2000011f
    ldrb r5, [r0]
    ldr r1, =0x20001d7d
    ldrb r2, [r1]
    cmp r5, r2
    beq .Lsbi_align
    strb r5, [r1]
    cmp r5, #0
    beq .Lsbi_empty
    ldr r1, =str_icon_sc_bar
    b .Lsbi_set
.Lsbi_empty:
    ldr r1, =str_empty
.Lsbi_set:
    mov r0, r4
    bl fn_lv_label_set_text
.Lsbi_align:
    cbz r5, .Lsbi_ret
    movs r5, #0
    str r5, [sp]
    movs r3, #6
    movs r2, #0x14
    ldr r1, =0x20000cb8
    ldr r1, [r1]
    mov r0, r4
    bl fn_lv_obj_align_to
.Lsbi_ret:
    add sp, #8
    pop {r4, r5, r6, pc}

@ ------------------------------------------------------------------
@ 1. Quick Menu Visual Refresh for Repurposed [0xf4] SC Card (at 0x0803b3cc)
@    Entry state inside 0x0803b1f0: r5 = 0x20001854, sp aligned (48B frame)
@    Sets [r5, #0xfc] icon to U+E702 and color purely by SC_FLAG_RAM:
@      ON  = #FFFFFF (stays pure white even when detached!)
@      OFF = #383838
@ ------------------------------------------------------------------
.global hook_qm_refresh_sc
.thumb_func
hook_qm_refresh_sc:
    ldr.w r4, [r5, #0xfc]
    cbz r4, .Lqmr_ret
    mov r0, r4
    bl fn_lv_obj_is_valid
    cbz r0, .Lqmr_ret
    ldr r1, =str_icon_qm_sc
    mov r0, r4
    bl fn_lv_label_set_text
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cbz r0, .Lqmr_off
    bl fn_lv_color_white
    b .Lqmr_apply
.Lqmr_off:
    ldr r0, =0x383838
    bl fn_lv_color_hex_2
.Lqmr_apply:
    mov r1, r0
    movs r2, #0
    mov r0, r4
    bl fn_lv_obj_set_style_text_color
.Lqmr_ret:
    add sp, #0x18
    pop.w {r4, r5, r6, r7, r8, pc}

@ ------------------------------------------------------------------
@ 2. Quick Menu Click Handler for Repurposed [0xf4] SC Card (at 0x08015e60)
@    Reached when target r4 == [0x20001854 + 0xf4] (Single Contact card).
@    - Off-camera ([0x20000a23] != 1): LOCKED OUT (ignore click completely!)
@    - Docked ([0x20000a23] == 1): toggle SC_FLAG_RAM, Option 1 TTL->M on ON,
@      refresh Quick Menu (SC icon + Mode icon) and main screen status bar icon.
@ ------------------------------------------------------------------
.global hook_qm_click_sc
.thumb_func
hook_qm_click_sc:
    ldr r0, =0x20000a23
    ldrb r0, [r0]
    cmp r0, #1
    bne .Lqmc_exit
    ldr r5, =0x2000011f
    ldrb r0, [r5]
    eor r0, r0, #1
    strb r0, [r5]
    cbz r0, .Lqmc_refresh
    bl sc_force_manual_if_ttl
.Lqmc_refresh:
    bl fn_qm_refresh_all
    bl sc_update_statusbar_icon
.Lqmc_exit:
    add sp, #0x14
    pop.w {r4, r5, r6, r7, r8, sb, sl, fp, pc}

@ ------------------------------------------------------------------
@ 3. Device Info (Screen 7) Hotshoe/X5 Info Merge + Right-Aligned USB Upgrade
@    Hooks 0x0805b2e6 (bl 0x0805712c for [r4, 0x140] Upgrade button).
@    - Creates subtle 1px divider (x=15, y=86, w=290, h=1, #383838)
@    - Creates X5 Model/Version/Battery widgets in stock 0x20001ee8 struct
@      (y=91, 115, 139) and immediately calls TriggerBattUpdate + TriggerInfoUpdate
@    - Creates compact USB Upgrade button (116x42 @ BOTTOM_RIGHT -10,-16 ->
@      x=194..310, y=114..156, zero overlap with any left text or divider!)
@      and returns its pointer in r0. Stock code then styles/hides it and
@      creates the "Hold SET 1s" modal dialog on top of everything.
@ ------------------------------------------------------------------
.global hook_screen7_add_x5
.thumb_func
hook_screen7_add_x5:
    push {r4, r5, r6, r7, r8, lr}
    sub sp, #16
    mov r4, r0                     @ r4 = scr7 ([0x20000bdc + 0x6c])
    ldr r5, =0x20001ee8            @ r5 = TriggerInfo widget struct
    ldr r0, =0x200000d8
    ldrb r0, [r0]
    ldr r1, =0x2000152c
    ldrb r6, [r1, r0]              @ r6 = language (0 = Chinese, !=0 = English)

    @ A. Subtle 1px divider line at (x=15, y=86, w=290, h=1)
    movw r0, #290
    movs r1, #1
    strd r0, r1, [sp]
    movs r3, #86
    movs r2, #15
    movs r1, #1                    @ LV_ALIGN_TOP_LEFT
    mov r0, r4
    bl fn_create_container
    mov r7, r0
    ldr r0, =0x20001d74            @ SC_DIV_PTR_RAM
    str r7, [r0]
    ldr r0, =0x383838
    bl fn_lv_color_hex
    mov r1, r0
    movs r2, #0
    mov r0, r7
    bl fn_lv_obj_set_style_bg_color
    movs r2, #0
    movs r1, #0xff
    mov r0, r7
    bl fn_lv_obj_set_style_bg_opa

    @ B. X5 Model label [r5, #0x00] at TOP_LEFT (15, 91)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x00]
    movs r3, #91
    movs r2, #15
    movs r1, #1
    bl fn_lv_obj_align
    movs r2, #0
    ldr r1, =0x0806ffd0
    mov r0, r7
    bl fn_lv_obj_set_style_text_font
    ldr r1, =str_empty
    mov r0, r7
    bl fn_lv_label_set_text

    @ C. X5 Version label [r5, #0x04] at TOP_LEFT (15, 115)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x04]
    movs r3, #115
    movs r2, #15
    movs r1, #1
    bl fn_lv_obj_align
    movs r2, #0
    ldr r1, =0x0806ffd0
    mov r0, r7
    bl fn_lv_obj_set_style_text_font
    ldr r1, =str_empty
    mov r0, r7
    bl fn_lv_label_set_text

    @ D. X5 Battery title label [r5, #0x08] at TOP_LEFT (15, 139)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x08]
    movs r3, #139
    movs r2, #15
    movs r1, #1
    bl fn_lv_obj_align
    movs r2, #0
    ldr r1, =0x0806ffd0
    mov r0, r7
    bl fn_lv_obj_set_style_text_font
    cmp r6, #0
    ite eq
    ldreq r1, =0x0805f094          @ Stock ROM "电量："
    ldrne r1, =0x0805f068          @ Stock ROM "Battery:"
    mov r0, r7
    bl fn_lv_label_set_text

    @ r8 = battery dx (0 for Chinese "电量：", 10 for English "Battery:")
    cmp r6, #0
    ite eq
    moveq r8, #0
    movne r8, #10

    @ E. X5 Battery outline [r5, #0x0c] (U+E6D3, font 0x080942b8, #686868)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x0c]
    movs r2, #0
    ldr r1, =0x080942b8
    bl fn_lv_obj_set_style_text_font
    movs r2, #0
    movs r1, #2
    mov r0, r7
    bl fn_lv_obj_set_style_text_align
    ldr r0, =0x686868
    bl fn_lv_color_hex
    mov r1, r0
    movs r2, #0
    mov r0, r7
    bl fn_lv_obj_set_style_text_color
    ldr r1, =0x0805f07c            @ Stock ROM "\ue6d3"
    mov r0, r7
    bl fn_lv_label_set_text
    movs r0, #0
    str r0, [sp]
    mov r3, r8
    movs r2, #0x14                 @ LV_ALIGN_OUT_RIGHT_MID
    ldr r1, [r5, #0x08]
    mov r0, r7
    bl fn_lv_obj_align_to

    @ F. X5 Battery green fill [r5, #0x10] (font 0x080942b8, #21DB68)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x10]
    movs r2, #0
    ldr r1, =0x080942b8
    bl fn_lv_obj_set_style_text_font
    movs r2, #0
    movs r1, #2
    mov r0, r7
    bl fn_lv_obj_set_style_text_align
    ldr r0, =0x21db68
    bl fn_lv_color_hex
    mov r1, r0
    movs r2, #0
    mov r0, r7
    bl fn_lv_obj_set_style_text_color
    ldr r1, =str_empty
    mov r0, r7
    bl fn_lv_label_set_text
    movs r0, #0
    str r0, [sp]
    mov r3, r8
    movs r2, #0x14
    ldr r1, [r5, #0x08]
    mov r0, r7
    bl fn_lv_obj_align_to

    @ G. X5 Charging bolt [r5, #0x18] (U+E6D2, font 0x080943a4, #FFFFFF)
    mov r0, r4
    bl fn_lv_label_create
    mov r7, r0
    str r7, [r5, #0x18]
    movs r2, #0
    ldr r1, =0x080943a4
    bl fn_lv_obj_set_style_text_font
    bl fn_get_white_color
    mov r1, r0
    movs r2, #0
    mov r0, r7
    bl fn_lv_obj_set_style_text_color
    ldr r1, =0x0805f088            @ Stock ROM "\ue6d2"
    mov r0, r7
    bl fn_lv_label_set_text
    movs r0, #0
    str r0, [sp]
    mvn r3, #0                     @ dx = -1
    movs r2, #9                    @ LV_ALIGN_CENTER
    ldr r1, [r5, #0x0c]
    mov r0, r7
    bl fn_lv_obj_align_to

    @ H. Immediately populate X5 Battery & Info text, save X5II/Cm shadow, and sync visibility
    ldr r0, =0x2000011e
    ldrb r0, [r0]
    ldr r1, =0x20001d78
    strb r0, [r1]
    ldr r0, =0x20000a31
    ldrb r0, [r0]
    strb r0, [r1, #1]
    ldr r0, =0x2000010d
    ldrb r0, [r0]
    and r0, r0, #7
    bl fn_trigger_batt_update
    bl fn_trigger_info_update
    bl sc_screen7_sync_visibility

    @ I. Create right-aligned compact USB Upgrade button (116x42 @ BOTTOM_RIGHT -10,-16)
    movs r0, #116                  @ w = 116 (fits "固件升级" 88px & "Upgrade" 82.5px cleanly)
    movs r1, #42                   @ h = 42
    movs r2, #1                    @ style = 1
    str r0, [sp]
    strd r1, r2, [sp, #4]
    mvn r3, #15                    @ y_ofs = -16 (y = 114..156, below y=86 divider)
    mvn r2, #9                     @ x_ofs = -10 (x = 194..310, >=23px gap from all left text)
    movs r1, #6                    @ LV_ALIGN_BOTTOM_RIGHT
    mov r0, r4
    bl fn_create_card
    add sp, #16
    pop {r4, r5, r6, r7, r8, pc}

@ ------------------------------------------------------------------
@ 3b. Helpers: Plan A Visibility Sync for Screen 7 Hotshoe Block
@     Docked ([0x20000a23] == 1) -> show divider + all 6 X5 widgets
@     Detached ([0x20000a23] != 1) -> hide divider + all 6 X5 widgets
@ ------------------------------------------------------------------
.thumb_func
sc_set_obj_hidden:
    cbz r0, .Lsoh_ret
    push {r4, r5, lr}
    sub sp, #4
    mov r4, r0
    mov r5, r1
    bl fn_lv_obj_is_valid
    cbz r0, .Lsoh_pop
    mov r0, r4
    movs r1, #1                    @ LV_OBJ_FLAG_HIDDEN
    cbz r5, .Lsoh_show
    bl fn_lv_obj_add_flag
    b .Lsoh_pop
.Lsoh_show:
    bl fn_lv_obj_clear_flag
.Lsoh_pop:
    add sp, #4
    pop {r4, r5, pc}
.Lsoh_ret:
    bx lr

.thumb_func
sc_screen7_sync_visibility:
    push {r4, r5, lr}
    sub sp, #4
    ldr r0, =0x20000a23
    ldrb r0, [r0]
    cmp r0, #1
    ite eq
    moveq r5, #0                   @ docked -> show (hide=0)
    movne r5, #1                   @ detached -> hide (hide=1)
    ldr r0, =0x20001d74
    ldr r0, [r0]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r4, =0x20001ee8
    ldr r0, [r4, #0x00]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r0, [r4, #0x04]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r0, [r4, #0x08]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r0, [r4, #0x0c]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r0, [r4, #0x10]
    mov r1, r5
    bl sc_set_obj_hidden
    ldr r0, [r4, #0x18]
    mov r1, r5
    bl sc_set_obj_hidden
    add sp, #4
    pop {r4, r5, pc}

@ ------------------------------------------------------------------
@ 3c. Screen 7 Live Info & Visibility Update (at 0x080555ea)
@     Original: bl 0x08031a40 (TriggerInfoUpdate)
@     Refreshes X5 text, immediately updates battery bars on dock,
@     updates X5II/Cm shadow, and shows/hides hotshoe block cleanly.
@ ------------------------------------------------------------------
.global hook_screen7_live_update
.thumb_func
hook_screen7_live_update:
    push {r4, lr}
    bl fn_trigger_info_update
    ldr r0, =0x2000011e
    ldrb r0, [r0]
    ldr r1, =0x20001d78
    strb r0, [r1]
    ldr r0, =0x20000a31
    ldrb r0, [r0]
    strb r0, [r1, #1]
    ldr r0, =0x20000a23
    ldrb r0, [r0]
    cmp r0, #1
    bne .Ls7lu_vis
    ldr r0, =0x2000010d
    ldrb r0, [r0]
    and r0, r0, #7
    bl fn_trigger_batt_update
.Ls7lu_vis:
    bl sc_screen7_sync_visibility
    pop {r4, pc}

@ ------------------------------------------------------------------
@ 3d. Screen 7 Detached Battery Animation Guard + Late X5II/Cm Refresh (at 0x0805560a)
@     Original: bl 0x0800d87c (TriggerBattAnim, r0 = [0x2000010d] & 7)
@     - Detached ([0x20000a23] != 1): skip battery animation completely
@     - Docked: also catch late-arriving X5II (0x2000011e) / Cm (0x20000a31) flags
@ ------------------------------------------------------------------
.global hook_screen7_batt_tick
.thumb_func
hook_screen7_batt_tick:
    ldr r1, =0x20000a23
    ldrb r1, [r1]
    cmp r1, #1
    bne .Ls7bt_ret
    ldr r1, =0x20001d78
    ldr r2, =0x2000011e
    ldrb r2, [r2]
    ldrb r3, [r1]
    cmp r2, r3
    bne .Ls7bt_meta
    ldr r2, =0x20000a31
    ldrb r2, [r2]
    ldrb r3, [r1, #1]
    cmp r2, r3
    beq .Ls7bt_anim
.Ls7bt_meta:
    push {r0, lr}
    ldr r2, =0x2000011e
    ldrb r2, [r2]
    strb r2, [r1]
    ldr r2, =0x20000a31
    ldrb r2, [r2]
    strb r2, [r1, #1]
    bl fn_trigger_info_update
    pop {r0, lr}
.Ls7bt_anim:
    b.w fn_trigger_batt_anim
.Ls7bt_ret:
    bx lr

@ ------------------------------------------------------------------
@ 4. Main Flash Screen Top Status Bar Indicator Icon
@    - Created at 0x080560e6 (wrapping bl 0x0800da50 inside 0x08055fdc)
@    - Re-aligned & refreshed at 0x08059860 (wrapping bl 0x0804b8e6)
@    - Monochrome white (#FFFFFF), pixel-snapped U+E701, LV_ALIGN_OUT_RIGHT_MID (0x14), dx=6, dy=0
@ ------------------------------------------------------------------
.global hook_statusbar_sc_icon
.thumb_func
hook_statusbar_sc_icon:
    push {r4, r5, lr}
    sub sp, #4
    mov r5, r0
    bl fn_statusbar_bat_helper
    mov r0, r5
    bl fn_lv_label_create
    mov r4, r0
    ldr r1, =0x20001d70
    str r4, [r1]
    ldr r1, =0x08088fe4
    movs r2, #0
    mov r0, r4
    bl fn_lv_obj_set_style_text_font
    bl fn_get_white_color
    mov r1, r0
    movs r2, #0
    mov r0, r4
    bl fn_lv_obj_set_style_text_color
    movs r1, #2
    movs r2, #0
    mov r0, r4
    bl fn_lv_obj_set_style_text_align
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    ldr r1, =0x20001d7d
    strb r0, [r1]
    cmp r0, #0
    beq .Lsb_empty
    ldr r1, =str_icon_sc_bar
    b .Lsb_set
.Lsb_empty:
    ldr r1, =str_empty
.Lsb_set:
    mov r0, r4
    bl fn_lv_label_set_text
    movs r0, #0
    str r0, [sp]
    movs r3, #6
    movs r2, #0x14
    ldr r1, =0x20000cb8
    ldr r1, [r1]
    mov r0, r4
    bl fn_lv_obj_align_to
    add sp, #4
    pop {r4, r5, pc}

.global hook_statusbar_realign
.thumb_func
hook_statusbar_realign:
    push {r4, lr}
    sub sp, #8
    movs r4, #0
    str r4, [sp]
    bl fn_lv_obj_align_to
    bl sc_update_statusbar_icon
    add sp, #8
    pop {r4, pc}

@ ------------------------------------------------------------------
@ 5. Flash Save / Load / Factory Reset persistence hooks
@ ------------------------------------------------------------------
.global hook_flash_save
.thumb_func
hook_flash_save:
    ldrb r1, [r1, #0x1a]
    and r1, r1, #0x7f
    ldr r2, =0x2000011f
    ldrb r2, [r2]
    cmp r2, #0
    it ne
    orrne r1, r1, #0x80
    strb.w r1, [r0, #0x4f]
    bx lr

.global hook_flash_load
.thumb_func
hook_flash_load:
    ldrb.w r1, [r4, #0x4f]
    lsrs r2, r1, #7
    ldr r3, =0x2000011f
    strb r2, [r3]
    and r1, r1, #0x7f
    strb r1, [r0, #0x1a]
    cbz r2, .Lfl_ret
    bl sc_force_manual_if_ttl
.Lfl_ret:
    pop {r4, r5, r6, pc}

.global hook_factory_reset
.thumb_func
hook_factory_reset:
    push {r1}
    strb r0, [r5, #0x1b]
    ldrb r6, [r6]
    ldr r1, =0x2000011f
    strb r0, [r1]
    pop {r1}
    bx lr

@ ------------------------------------------------------------------
@ 6. Docked 0xD0 packet hook (at 0x0802869e)
@    Original: ldrb.w r0, [fp, #0x4b]
@    Packs SC ON (bit 7) + iT32 Auto Off (bits 6:5, 0=OFF/1=30m/2=60m/3=90m)
@    into [sp, #3] (rx_buf[4] on X5; stock only uses bit 0).
@ ------------------------------------------------------------------
.global hook_d0_sc_flag
.thumb_func
hook_d0_sc_flag:
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cmp r0, #0
    beq .Ld0_orig
    push {r1, r2}
    ldr r1, =0x200000d5
    ldrb r1, [r1]
    ldr r2, =0x2000152c
    ldrb r1, [r2, r1]
    and r1, r1, #3
    lsls r1, r1, #5
    orr r1, r1, #0x80
    ldrb r0, [sp, #11]
    orr r0, r0, r1
    strb r0, [sp, #11]
    pop {r1, r2}
.Ld0_orig:
    ldrb.w r0, [fp, #0x4b]
    bx lr

@ ------------------------------------------------------------------
@ 7. Flash_Fire safety hook (at 0x08018258)
@    Original: tst.w r0, #3
@ ------------------------------------------------------------------
.global hook_flash_fire_sc
.thumb_func
hook_flash_fire_sc:
    tst.w r0, #3
    bne .Lff_ret
    push {r1}
    ldr r1, =0x2000011f
    ldrb r1, [r1]
    cmp r1, #0
    pop {r1}
.Lff_ret:
    bx lr

@ ------------------------------------------------------------------
@ 8. Option 1: Touch Mode Button hook (at 0x08015cc8)
@    Original: ldrb.w r1, [fp]  (fp = 0x20000828, r3 = 0x20000af9)
@    When SC_FLAG_RAM != 0 and wireless != 3 (TX):
@      cycle M (1) <-> Multi (2) only (skip TTL, no TCM)
@ ------------------------------------------------------------------
.global hook_touch_mode_sc
.thumb_func
hook_touch_mode_sc:
    ldrb.w r1, [fp]
    cmp r1, #3
    beq .Ltm_orig
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cbz r0, .Ltm_orig
    ldrb r0, [r3]
    and r1, r0, #3
    and r0, r0, #0xf8
    cmp r1, #1
    ite eq
    orreq r0, r0, #2
    orrne r0, r0, #1
    strb r0, [r3]
    b.w orig_touch_mode_ui
.Ltm_orig:
    b.w orig_touch_mode_cont

@ ------------------------------------------------------------------
@ 9. Option 1: Physical / Quick Mode Toggle hook (at 0x08020a80)
@    Original: ldr r0, [pc, #0x34]; ldr r1, [pc, #0x38]
@    When SC_FLAG_RAM != 0 and wireless != 3 (TX):
@      respect [0x20000af4] in standalone, then toggle M (1) <-> Multi (2)
@ ------------------------------------------------------------------
.global hook_phys_mode_sc
.thumb_func
hook_phys_mode_sc:
    ldr r0, =0x20000828
    ldr r1, =0x20000af9
    ldrb r2, [r0]
    cmp r2, #3
    beq .Lpm_orig
    ldr r3, =0x2000011f
    ldrb r3, [r3]
    cbz r3, .Lpm_orig
    cbnz r2, .Lpm_toggle
    ldr r3, =0x20000af4
    ldrb r3, [r3]
    cbnz r3, .Lpm_ret
.Lpm_toggle:
    ldrb r0, [r1]
    and r2, r0, #3
    and r0, r0, #0xfc
    cmp r2, #1
    ite eq
    orreq r0, r0, #2
    orrne r0, r0, #1
    strb r0, [r1]
.Lpm_ret:
    bx lr
.Lpm_orig:
    b.w orig_phys_mode_cont

@ ------------------------------------------------------------------
@ 10. Option 1: Wireless-mode transition hook (at 0x0801fd6c inside 0x0801fca4)
@     Original: strb.w r1, [fp, #2]  (r1 = new wireless_mode: 0/3/4)
@     When entering Standalone (0) or RX (4) while SC is ON, force TTL->M
@     before UI renders.
@ ------------------------------------------------------------------
.global hook_wireless_change_sc
.thumb_func
hook_wireless_change_sc:
    strb.w r1, [fp, #2]
    cmp r1, #3
    beq .Lwc_ret
    push {r0, r2}
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cbz r0, .Lwc_pop
    ldr r0, =0x20000af9
    ldrb r2, [r0]
    tst r2, #3
    itt eq
    orreq r2, r2, #1
    strbeq r2, [r0]
.Lwc_pop:
    pop {r0, r2}
.Lwc_ret:
    bx lr

@ ------------------------------------------------------------------
@ 10b. Pre-Screen0/Screen2 SC Guard (at 0x0802d708 & 0x0802d748)
@      Fixes race bug when exiting TX (Gr=TTL -> af9=0) to Standalone/RX:
@      Enforces TTL->M BEFORE Screen0_Create/Screen2_Create and fn_qm_refresh_all
@      so neither the main screen (and its [r7,0x15] cache!) nor Quick Menu
@      ever renders or freezes on "TTL" when SC is ON!
@ ------------------------------------------------------------------
.global hook_screen0_sc_guard
.thumb_func
hook_screen0_sc_guard:
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cbz r0, .Ls0_orig
    push {r4, lr}
    bl sc_force_manual_if_ttl
    pop {r4, lr}
.Ls0_orig:
    b.w fn_screen0_create

.global hook_screen2_sc_guard
.thumb_func
hook_screen2_sc_guard:
    ldr r0, =0x2000011f
    ldrb r0, [r0]
    cbz r0, .Ls2_orig
    push {r4, lr}
    bl sc_force_manual_if_ttl
    pop {r4, lr}
.Ls2_orig:
    b.w fn_screen2_create

@ ------------------------------------------------------------------
@ 10c. 2.4G RX 0xB1 TTL-mode Guard (at 0x08026976 inside 0x080268fc)
@      Original: and r1, r1, #0xfc  (sets [0x20000af9] = TTL(0))
@      When SC_FLAG_RAM != 0: ignore incoming 0xB1 TTL(0) packets so
@      off-camera 2.4G triggers can never force iT32 into TTL while SC is ON.
@      (Keeps M/Multi untouched; normalizes to M(1) only if somehow TTL.)
@ ------------------------------------------------------------------
.global hook_rx_mode_ttl_sc
.thumb_func
hook_rx_mode_ttl_sc:
    ldr r2, =0x2000011f
    ldrb r2, [r2]
    cbnz r2, .Lrxm_sc
    and r1, r1, #0xfc
    b.w orig_rx_mode_store
.Lrxm_sc:
    tst r1, #3
    bne .Lrxm_ignore
    orr r1, r1, #1
    b.w orig_rx_mode_store
.Lrxm_ignore:
    b.w orig_rx_mode_exit

@ ------------------------------------------------------------------
@ 11. 2.4G RF / CC2500 RX Reliability Fixes (fixes stock detach lockout!)
@     A. cc_strobe_helper: clean CC2500 SPI strobe (r0 = strobe byte)
@     B. hook_cc_init_rx (at 0x0802321c): mask EXTI8 during SPI, write
@        PKTLEN=4 in IDLE, arm & clear EXTI8 BEFORE SRX (eliminates
@        stock 700us post-SRX pending-wipe & SPI collision race!)
@     C. hook_rf_task_rx (at 0x08027566): mask EXTI8 before SyncWord/PA,
@        and ALWAYS re-enter RX even on ID-only change (fixes stock bug
@        where ID change left CC2500 stuck in IDLE!)
@     D. hook_wireless_rx_init (at 0x08031198): atomically sync ID/CH/PA
@        and shadows on detach -> eliminates redundant 2nd CC2500 init
@        50ms after detach!
@     E. hook_rx_watchdog (wrapping 0x08055d72 bl 0x08031814): every
@        200ms in RX mode, atomically probes CC2500 MARCSTATE (0xF5) &
@        EXTI->IMR[8] (aborting if EXTI->PR[8] is pending) and auto-
@        recovers if stuck in IDLE / RXFIFO_OVERFLOW / SLEEP!
@ ------------------------------------------------------------------
.thumb_func
cc_strobe_helper:
    push {r4, lr}
    mov r4, r0
    bl fn_cc_cs_low
    mov r0, r4
    bl fn_cc_spi_write
    ldr r0, =0x40020800
    mov.w r1, #0x8000
    bl fn_gpio_set
    pop {r4, pc}

.global hook_cc_init_rx
.thumb_func
hook_cc_init_rx:
    @ Entry from 0x0802321c inside 0x08023128:
    @   stack already has {r4, r5, r6, lr} (16B, 8B-aligned)
    @   r4 = r1 = channel, r5 = 0x40020800 (GPIOC)
    mov.w r0, #0x100
    movs r1, #0
    bl fn_exti_imr_cfg             @ disable EXTI8 before touching SPI!
    mov r0, r4
    bl fn_cc_set_ch                @ FREQ2/1/0 for channel
    movs r0, #10
    bl fn_delay_us
    movs r0, #0x36                 @ SIDLE
    bl cc_strobe_helper
    movs r0, #0x33                 @ SCAL
    bl cc_strobe_helper
    movw r0, #1000
    bl fn_delay_us                 @ 1ms VCO calibration settle
    @ Stock RF switch GPIOs (0x0802325c..0x08023272): PA10=0, PB0=1
    ldr r1, =0x40020000
    mov.w r0, #0x04000000
    str r0, [r1, #0x18]
    ldr r1, =0x40020418
    movs r0, #1
    str r0, [r1]
    nop
    nop
    nop
    nop
    nop
    movs r0, #0x3a                 @ SFRX
    bl cc_strobe_helper
    movs r1, #4
    movs r0, #6
    bl fn_cc_write_reg             @ PKTLEN = 4 while in IDLE
    bl fn_exti8_enable             @ arm EXTI8 & clear PR[8] BEFORE SRX!
    movs r0, #0x34                 @ SRX (now live with ZERO blind window!)
    bl cc_strobe_helper
    pop {r4, r5, r6, pc}

.global hook_rf_task_rx
.thumb_func
hook_rf_task_rx:
    @ Entry from 0x08027566 inside 0x080273d0: r7 = 0x20000828, sp 8B-aligned
    ldrb r1, [r7, #0x17]           @ shadow wireless mode
    cmp r1, #4
    bne .Lrft_reinit
    ldrb r1, [r7, #0x0b]           @ shadow ID
    ldrb r0, [r7, #3]              @ current ID
    cmp r1, r0
    bne .Lrft_reinit
    ldrb r1, [r7, #0x0a]           @ shadow CH
    ldrb r0, [r7, #1]              @ current CH
    cmp r1, r0
    beq .Lrft_done
.Lrft_reinit:
    mov.w r0, #0x100
    movs r1, #0
    bl fn_exti_imr_cfg             @ mask EXTI8 before SyncWord/PA SPI!
    ldrb r1, [r7, #0x0b]
    ldrb r0, [r7, #3]
    cmp r1, r0
    bne .Lrft_sync
    ldrb r1, [r7, #0x17]
    cmp r1, #4
    beq .Lrft_pa
.Lrft_sync:
    strb r0, [r7, #0x0b]
    bl fn_sync_scal                @ SyncWord + SCAL (1ms)
.Lrft_pa:
    ldrb r0, [r7, #1]
    strb r0, [r7, #0x0a]
    movs r0, #4
    strb r0, [r7, #0x17]
    movs r0, #0
    bl fn_pa_scal                  @ SIDLE + PA + SCAL (1ms)
    ldrb r1, [r7, #1]
    ldrb r0, [r7]
    bl fn_cc_init_rx               @ race-free RX init -> re-enables EXTI8 + SRX
.Lrft_done:
    b.w orig_rf_task_done

.global hook_wireless_rx_init
.thumb_func
hook_wireless_rx_init:
    @ Wraps 0x08031198 (bl 0x08023118) inside 0x08031094
    ldr r0, =0x20000828
    ldrb r1, [r0]
    cmp r1, #4
    bne .Lwri_stock
    push {r4, lr}
    mov r4, r0
    mov.w r0, #0x100
    movs r1, #0
    bl fn_exti_imr_cfg             @ mask EXTI8 across full detach init
    ldrb r0, [r4, #3]
    strb r0, [r4, #0x0b]           @ sync ID shadow
    bl fn_sync_scal
    ldrb r0, [r4, #1]
    strb r0, [r4, #0x0a]           @ sync CH shadow
    movs r0, #4
    strb r0, [r4, #0x17]           @ sync mode shadow (prevents 2nd init 50ms later!)
    movs r0, #0
    bl fn_pa_scal
    ldrb r1, [r4, #1]
    ldrb r0, [r4]
    bl fn_cc_init_rx
    pop {r4, pc}
.Lwri_stock:
    b.w fn_cc_init_w

.global hook_rx_watchdog
.thumb_func
hook_rx_watchdog:
    @ Wraps 0x08055d72 (bl 0x08031814) in main 5ms loop
    push {r4, r5, lr}
    sub sp, #4
    bl fn_rx_recov                 @ stock RX recovery countdown
    ldr r4, =0x20000828
    ldrb r0, [r4]
    cmp r0, #4
    bne .Lrwd_reset
    ldrb r0, [r4, #6]              @ CC2500 init fault
    cmp r0, #0
    bne .Lrwd_ret
    ldrb r0, [r4, #0x19]           @ stock RX recovery active
    cmp r0, #0
    bne .Lrwd_ret
    ldr r0, =0x20000b70            @ sleep flag
    ldrb r0, [r0]
    cmp r0, #0
    bne .Lrwd_ret
    ldr r0, =0x200000a4            @ active flags (bit 2)
    ldrb r0, [r0]
    tst r0, #4
    beq .Lrwd_ret
    ldr r0, =0x20000b35            @ flash/TTL pre-flash busy
    ldrb r0, [r0]
    cmp r0, #0
    bne .Lrwd_ret
    ldr r1, =0x20001d7c            @ RF_WD_CNT_RAM
    ldrb r0, [r1]
    adds r0, r0, #1
    cmp r0, #40                    @ 40 * 5ms = 200ms
    blo .Lrwd_store
    movs r0, #0
    strb r0, [r1]
    cpsid i
    ldr r5, =0x40013c14            @ EXTI->PR
    ldr r0, [r5]
    tst r0, #0x100                 @ EXTI8 pending? Let ISR process packet!
    bne .Lrwd_ei
    bl fn_cc_cs_low
    movs r0, #0xf5                 @ MARCSTATE (0x35 | 0xC0 burst status read)
    bl fn_cc_spi_write
    bl fn_cc_spi_read
    and r5, r0, #0x1f              @ MARCSTATE[4:0]
    ldr r0, =0x40020800
    mov.w r1, #0x8000
    bl fn_gpio_set                 @ CSn HIGH
    ldr r0, =0x40013c14            @ re-check EXTI->PR after ~10us probe
    ldr r0, [r0]
    tst r0, #0x100                 @ packet finished during probe? Do NOT flush!
    bne .Lrwd_ei
    subs r0, r5, #8                @ healthy RX/calibrating: 0x08..0x0F
    cmp r0, #7
    bhi .Lrwd_heal
    ldr r0, =0x40013c00            @ also verify EXTI->IMR bit 8 is armed
    ldr r0, [r0]
    tst r0, #0x100
    bne .Lrwd_ei
.Lrwd_heal:
    mov.w r0, #0x100
    movs r1, #0
    bl fn_exti_imr_cfg
    cpsie i
    ldrb r1, [r4, #1]
    movs r0, #4
    bl fn_cc_init_rx               @ atomic SIDLE+SCAL+SFRX+EXTI8+SRX recovery
    b .Lrwd_ret
.Lrwd_ei:
    cpsie i
    b .Lrwd_ret
.Lrwd_reset:
    ldr r1, =0x20001d7c
    movs r0, #0
.Lrwd_store:
    strb r0, [r1]
.Lrwd_ret:
    add sp, #4
    pop {r4, r5, pc}

@ ------------------------------------------------------------------
@ 12a. Boot Dock-State Sync — Direction A (at 0x08028bba)
@      Original: ldrb.w r0, [r6, #0x38]
@      When booting docked ([r6, #0x38] == 2) and X5 sends 0xD0:
@        - If [0x20000828] != 4 (already docked 0/3): set [r6, #0x37] = r7 (stock!)
@        - If [0x20000828] == 4 (powered off detached): leave [r6, #0x37] = 0 so
@          0x0801cb96 automatically runs the standard detached->docked transition.
@      Clobbers only r0 (preserves r1..r12).
@ ------------------------------------------------------------------
.global hook_boot_dock_sync
.thumb_func
hook_boot_dock_sync:
    ldrb.w r0, [r6, #0x38]
    cmp r0, #2
    bne .Lbds_other
    ldr r0, =0x20000828
    ldrb r0, [r0]
    cmp r0, #4
    it ne
    strbne.w r7, [r6, #0x37]
    b.w orig_boot_dock_set3
.Lbds_other:
    cmp r0, #1
    beq .Lbds_set3
    b.w orig_boot_dock_skip
.Lbds_set3:
    b.w orig_boot_dock_set3

@ ------------------------------------------------------------------
@ 12b. Boot Dock-State Sync — Direction B (at 0x0801ca6c)
@      Original: ldrb.w r0, [r6, #0x38]; cmp r0, #3; bne 0x0801cb60
@      When booting detached ([r6, #0x38] == 0xFF) and PC13 is LOW for 160ms:
@        - If [0x20000828] == 4 (already detached): jump to 0x0801cb60 (stock!)
@        - If [0x20000828] != 4 (powered off docked 0/3): jump to 0x0801ca74 so
@          stock detach flow saves old mode in [r6, #0x3f] and switches to RX (4).
@      Clobbers only r0.
@ ------------------------------------------------------------------
.global hook_boot_detach_sync
.thumb_func
hook_boot_detach_sync:
    ldrb.w r0, [r6, #0x38]
    cmp r0, #3
    beq .Lbdt_detach
    cmp r0, #0xff
    bne .Lbdt_skip
    ldr r0, =0x20000828
    ldrb r0, [r0]
    cmp r0, #4
    beq .Lbdt_skip
.Lbdt_detach:
    b.w orig_boot_detach_run
.Lbdt_skip:
    b.w orig_boot_detach_skip

.ltorg

.align 2
str_icon_qm_sc:
    .byte 0xee, 0x9c, 0x82, 0x00
.align 2
str_icon_sc_bar:
    .byte 0xee, 0x9c, 0x81, 0x00
.align 2
str_empty:
    .byte 0x00
"""

IT32_EXTERNS = {
    "fn_lv_color_hex": 0x08042A7C,
    "fn_lv_color_hex_2": 0x08042AA0,
    "fn_get_white_color": 0x08042B7A,
    "fn_lv_color_white": 0x08042BA4,
    "fn_lv_obj_set_style_bg_color": 0x0804FDC8,
    "fn_lv_obj_set_style_bg_opa": 0x0804FDE0,
    "fn_lv_label_set_text": 0x0804AB8C,
    "fn_lv_label_create": 0x08049E04,
    "fn_lv_obj_set_style_text_font": 0x0804FF04,
    "fn_lv_obj_set_style_text_color": 0x0804FEEC,
    "fn_lv_obj_set_style_text_align": 0x0804FEE2,
    "fn_lv_obj_align": 0x0804B8CA,
    "fn_lv_obj_align_to": 0x0804B8E6,
    "fn_lv_obj_is_valid": 0x0804E4B4,
    "fn_lv_obj_get_parent": 0x0804CE44,
    "fn_lv_obj_add_flag": 0x0804B792,
    "fn_lv_obj_clear_flag": 0x0804C0BE,
    "fn_statusbar_bat_helper": 0x0800DA50,
    "fn_create_card": 0x0805712C,
    "fn_create_container": 0x08057410,
    "fn_qm_refresh_all": 0x0803B1F0,
    "fn_trigger_batt_anim": 0x0800D87C,
    "fn_trigger_batt_update": 0x0800D9C4,
    "fn_trigger_info_update": 0x08031A40,
    "fn_screen0_create": 0x0805B9B0,
    "fn_screen2_create": 0x0805E078,
    "orig_touch_mode_cont": 0x08015CCC,
    "orig_touch_mode_ui": 0x08015D0C,
    "orig_phys_mode_cont": 0x08020A84,
    "orig_rx_mode_store": 0x080269DE,
    "orig_rx_mode_exit": 0x08026F04,
    "orig_rf_task_done": 0x0802746A,
    "fn_exti8_enable": 0x08018874,
    "fn_exti_imr_cfg": 0x0803B9C4,
    "fn_cc_init_w": 0x08023118,
    "fn_cc_init_rx": 0x08023128,
    "fn_pa_scal": 0x08026890,
    "fn_cc_set_ch": 0x0802EA48,
    "fn_sync_scal": 0x0802EAC8,
    "fn_rx_recov": 0x08031814,
    "fn_delay_us": 0x08036C28,
    "fn_gpio_set": 0x0803D982,
    "fn_cc_write_reg": 0x0803E3C4,
    "fn_cc_spi_read": 0x0803E3F8,
    "fn_cc_spi_write": 0x0803E484,
    "fn_cc_cs_low": 0x0803E508,
    "orig_boot_dock_set3": 0x08028BD0,
    "orig_boot_dock_skip": 0x08028BD4,
    "orig_boot_detach_run": 0x0801CA74,
    "orig_boot_detach_skip": 0x0801CB60,
}


def patch_bytes(data: bytearray, addr: int, expected_hex: str, new_bytes: bytes, desc: str):
    off = addr - IT32_BASE
    exp = bytes.fromhex(expected_hex)
    got = bytes(data[off: off + len(exp)])
    assert got == exp, f"[{desc}] mismatch at 0x{addr:08x}: expected {exp.hex()}, got {got.hex()}"
    assert len(new_bytes) == len(exp), f"[{desc}] length mismatch: {len(new_bytes)} vs {len(exp)}"
    data[off: off + len(new_bytes)] = new_bytes
    print(f"  patched 0x{addr:08x} ({desc}): {exp.hex()} -> {new_bytes.hex()}")


def build_lv_group_reorder(base_addr: int, base_reg: int, grp_reg: int) -> bytes:
    """Build exact 36-byte in-place lv_group_add_obj sequence for offsets [0x14, 0x74, 0xd4, 0xf4]."""
    assert (base_reg, grp_reg) in ((4, 5), (5, 4))
    ldr_grp = b"\x28\x68" if grp_reg == 5 else b"\x20\x68"
    ldr_14 = b"\x61\x69" if base_reg == 4 else b"\x69\x69"
    ldr_74 = b"\x61\x6f" if base_reg == 4 else b"\x69\x6f"
    ldrw_d4 = b"\xd4\xf8\xd4\x10" if base_reg == 4 else b"\xd5\xf8\xd4\x10"
    ldrw_f4 = b"\xd4\xf8\xf4\x10" if base_reg == 4 else b"\xd5\xf8\xf4\x10"

    out = bytearray()
    cur = base_addr
    for ldr_item in (ldr_14, ldr_74, ldrw_d4, ldrw_f4):
        out.extend(ldr_item)
        cur += len(ldr_item)
        out.extend(ldr_grp)
        cur += len(ldr_grp)
        out.extend(encode_thumb_bl(cur, 0x08048330))
        cur += 4
    assert len(out) == 36
    return bytes(out)


def patch_it32_main(data: bytearray, glyphs_json_path: str):
    cave_slice = data[FONT_CAVE_ADDR - IT32_BASE: 0x080A0000 - IT32_BASE]
    assert all(b == 0xFF for b in cave_slice), "iT32_MAIN cave region not 0xFF!"

    # 1. Build & link 2 LVGL fallback icon fonts (QM icon U+E702 + pixel-snapped Status Bar icon U+E701)
    font_end, font_map = build_fallback_fonts(data, glyphs_json_path, FONT_CAVE_ADDR)
    print(f"Built {len(font_map)} LVGL fallback fonts: 0x{FONT_CAVE_ADDR:08x}..0x{font_end:08x} ({font_end - FONT_CAVE_ADDR} bytes)")
    assert font_end <= CODE_CAVE_ADDR, f"Fonts overflowed into CODE_CAVE_ADDR (0x{font_end:08x} > 0x{CODE_CAVE_ADDR:08x})"

    # 2. Assemble Thumb-2 code cave
    cave_bytes, syms = assemble_thumb(IT32_ASM, CODE_CAVE_ADDR, IT32_EXTERNS, "thumbv7em-none-eabi")
    print(f"Assembled iT32_MAIN code cave: 0x{CODE_CAVE_ADDR:08x}..0x{CODE_CAVE_ADDR + len(cave_bytes):08x} ({len(cave_bytes)} bytes)")
    for k in sorted(syms):
        if k.startswith(("hook_", "sc_", "str_")):
            print(f"    {k:28s} = 0x{syms[k]:08x}")
    assert CODE_CAVE_ADDR + len(cave_bytes) <= 0x080A0000, "Code cave overflow!"

    data[CODE_CAVE_ADDR - IT32_BASE: CODE_CAVE_ADDR - IT32_BASE + len(cave_bytes)] = cave_bytes

    # 3A. Quick Menu 4-card coordinate shift (exact 2x4 8-card layout, all 145x71!)
    patch_bytes(data, 0x080160F4, "0023a5221946", bytes.fromhex("a2230a220021"), "QM [0xf4] SC -> Row2 Left (10,162)")
    patch_bytes(data, 0x0801615C, "51230a22", bytes.fromhex("0023a522"), "QM [0x14] 2.4G -> Row0 Right (165,0)")
    patch_bytes(data, 0x080161C2, "a522", bytes.fromhex("0a22"), "QM [0x74] Role -> Row1 Left (10,81)")
    patch_bytes(data, 0x08016276, "a2230a22", bytes.fromhex("5123a522"), "QM [0xd4] ModelLamp -> Row1 Right (165,81)")

    # 3B. Quick Menu physical-dial lv_group focus order (exact 36B in-place reorder)
    grp1_exp = "d4f8f41028680af056f9616928680af052f9616f28680af04ef9d4f8d41028680af049f9"
    grp2_exp = "d5f8f41020680af025f9696920680af021f9696f20680af01df9d5f8d41020680af018f9"
    patch_bytes(data, 0x0803E07A, grp1_exp, build_lv_group_reorder(0x0803E07A, 4, 5), "QM lv_group order #1")
    patch_bytes(data, 0x0803E0DC, grp2_exp, build_lv_group_reorder(0x0803E0DC, 5, 4), "QM lv_group order #2")

    # 3C. Quick Menu SC refresh & click (with off-camera lockout)
    patch_bytes(data, 0x0803B3CC, "30780128", encode_thumb2_bw(0x0803B3CC, syms["hook_qm_refresh_sc"]), "QM refresh SC icon/color")
    patch_bytes(data, 0x08015E60, "38480078", encode_thumb2_bw(0x08015E60, syms["hook_qm_click_sc"]), "QM click SC toggle + detach lock")

    # 3D. Device Info (Screen 7) Hotshoe/X5 Info merge + live refresh + right-aligned USB Upgrade btn
    patch_bytes(data, 0x0805B272, "2d23", bytes.fromhex("2223"), "Screen7 iT32 Model y=45->34")
    patch_bytes(data, 0x0805B2A0, "4b23", bytes.fromhex("3a23"), "Screen7 iT32 Version y=75->58")
    patch_bytes(data, 0x0805B2E6, "fbf721ff", encode_thumb_bl(0x0805B2E6, syms["hook_screen7_add_x5"]), "Screen7 add X5 Info + right Upgrade btn")
    patch_bytes(data, 0x08053F9C, "0c28", bytes.fromhex("0728"), "Live X5 Info refresh on Screen 7")
    patch_bytes(data, 0x080555EA, "dcf729fa", encode_thumb_bl(0x080555EA, syms["hook_screen7_live_update"]), "Screen7 live info + hide/show sync")
    patch_bytes(data, 0x0805560A, "b8f737f9", encode_thumb_bl(0x0805560A, syms["hook_screen7_batt_tick"]), "Screen7 detached batt guard + X5II/Cm refresh")

    # 3E. Status bar icon, Flash persistence, 0xD0 sync, Flash_Fire safety, Option 1 Mode skip
    patch_bytes(data, 0x080560E6, "b7f7b3fc", encode_thumb_bl(0x080560E6, syms["hook_statusbar_sc_icon"]), "main screen status icon")
    patch_bytes(data, 0x08059860, "f2f741f8", encode_thumb_bl(0x08059860, syms["hook_statusbar_realign"]), "main screen status realign")
    patch_bytes(data, 0x08014878, "897e80f84f107047", encode_thumb2_bw(0x08014878, syms["hook_flash_save"]) + b"\x00\xbf\x00\xbf", "FlashSave")
    patch_bytes(data, 0x08040A18, "94f84f10817670bd", encode_thumb2_bw(0x08040A18, syms["hook_flash_load"]) + b"\x00\xbf\x00\xbf", "FlashLoad")
    patch_bytes(data, 0x08015242, "e8763678", encode_thumb_bl(0x08015242, syms["hook_factory_reset"]), "FactoryReset")
    patch_bytes(data, 0x0802869E, "9bf84b00", encode_thumb_bl(0x0802869E, syms["hook_d0_sc_flag"]), "0xD0 SC flag")
    patch_bytes(data, 0x08018258, "10f0030f", encode_thumb_bl(0x08018258, syms["hook_flash_fire_sc"]), "Flash_Fire SC safety")
    patch_bytes(data, 0x08015CC8, "9bf80010", encode_thumb2_bw(0x08015CC8, syms["hook_touch_mode_sc"]), "Touch Mode skip TTL")
    patch_bytes(data, 0x08020A80, "0d480e49", encode_thumb2_bw(0x08020A80, syms["hook_phys_mode_sc"]), "Physical Mode skip TTL")
    patch_bytes(data, 0x0801FD6C, "8bf80210", encode_thumb_bl(0x0801FD6C, syms["hook_wireless_change_sc"]), "Wireless change TTL->M")
    patch_bytes(data, 0x0802D708, "2ef052f9", encode_thumb_bl(0x0802D708, syms["hook_screen0_sc_guard"]), "Pre-Screen0 SC TTL->M guard")
    patch_bytes(data, 0x0802D748, "30f096fc", encode_thumb_bl(0x0802D748, syms["hook_screen2_sc_guard"]), "Pre-Screen2 SC TTL->M guard")
    patch_bytes(data, 0x08026976, "01f0fc01", encode_thumb2_bw(0x08026976, syms["hook_rx_mode_ttl_sc"]), "2.4G RX 0xB1 TTL guard")

    # 3F. 2.4G RF / CC2500 RX & Detach Reliability Fixes (fixes stock detach lockout!)
    #   1) EXTI9_5_IRQHandler: clear EXTI->PR[8] BEFORE calling RF_RX (0x08022e94 -> SRX),
    #      so a follow-up packet (0xC2) can never have its pending edge wiped after SRX.
    exti8_new = (
        bytes.fromhex("4ff48070c8f80000")
        + encode_thumb_bl(0x08016BD2, 0x08022E94)
        + bytes.fromhex("3078012804bfaaf800508bf80050")
    )
    patch_bytes(
        data, 0x08016BCA,
        "0cf063f93078012804bfaaf800508bf800504ff48070c8f80000",
        exti8_new, "EXTI8 clear PR[8] before RF_RX/SRX",
    )
    #   2) CC2500_Init_RX (0x0802321c): mask EXTI8 during SPI, arm EXTI8 BEFORE SRX (no 700us blind wipe)
    patch_bytes(
        data, 0x0802321C, "08460bf013fc",
        encode_thumb2_bw(0x0802321C, syms["hook_cc_init_rx"]) + b"\x00\xbf",
        "CC2500_Init_RX race-free EXTI8/SRX",
    )
    #   3) RF_Task RX branch (0x08027566): mask EXTI8 during SyncWord/PA + re-enter RX on ID change
    patch_bytes(
        data, 0x08027566, "f97af8788142",
        encode_thumb2_bw(0x08027566, syms["hook_rf_task_rx"]) + b"\x00\xbf",
        "RF_Task RX safe SyncWord/PA/RX",
    )
    #   4) Wireless change (0x08031198): atomic detach RX init + shadow sync (eliminates 50ms double-init)
    patch_bytes(
        data, 0x08031198, "f1f7beff",
        encode_thumb_bl(0x08031198, syms["hook_wireless_rx_init"]),
        "Wireless change atomic RX init",
    )
    #   5) RX_Recov (0x08031834): route post-TTL RX recovery through race-free CC2500_Init_RX
    rx_recov_new = (
        bytes.fromhex("49780420bde87040")
        + encode_thumb2_bw(0x0803183C, 0x08023128)
    )
    patch_bytes(
        data, 0x08031834, "36240cf067fe20460cf022fe",
        rx_recov_new, "RX_Recov via race-free CC2500_Init_RX",
    )
    #   6) Main 5ms loop (0x08055d72): 200ms atomic MARCSTATE/EXTI8 RX watchdog
    patch_bytes(
        data, 0x08055D72, "dbf74ffd",
        encode_thumb_bl(0x08055D72, syms["hook_rx_watchdog"]),
        "200ms CC2500 MARCSTATE RX watchdog",
    )
    #   7) Detach debounce (0x0801ca64): 8*40ms (320ms) -> 4*40ms (160ms, RX ready at ~180ms < X5 210ms!)
    patch_bytes(data, 0x0801CA64, "0828", bytes.fromhex("0428"), "Detach debounce 320ms -> 160ms")

    # 3G. Boot Dock-State Auto-Sync (Direction A + Direction B)
    patch_bytes(
        data, 0x08028BBA, "96f83800",
        encode_thumb2_bw(0x08028BBA, syms["hook_boot_dock_sync"]),
        "Boot dock-state sync (detached->docked)",
    )
    patch_bytes(
        data, 0x0801CA6C, "96f83800032875d1",
        encode_thumb2_bw(0x0801CA6C, syms["hook_boot_detach_sync"]) + b"\x00\xbf\x00\xbf",
        "Boot dock-state sync (docked->detached)",
    )

    return syms, font_map


if __name__ == "__main__":
    stock_path = Path(sys.argv[1]) if len(sys.argv) > 1 else SCRIPT_DIR.parent / "stock" / "iT32_V1.18.bin"
    orig = stock_path.read_bytes()
    buf = bytearray(orig)
    syms, fmap = patch_it32_main(buf, str(SCRIPT_DIR / "glyphs_qm.json"))
    out_path = SCRIPT_DIR.parent / "test_it32_patched.bin"
    out_path.write_bytes(buf)
    print(f"Wrote test output to {out_path}")
