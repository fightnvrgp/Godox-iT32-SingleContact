#!/usr/bin/env python3
"""Patch all 7 embedded X5 Cortex-M0 firmwares for Single Contact Mode."""
import struct
import sys

from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from asm_util import assemble_thumb, encode_thumb_bl

X5_BASE = 0x08002000
# Verified zero-reference 64B alignment gap (0x200000C0..0x200000FF) between the 48-word
# SRAM vector table copy (0x20000000..0x200000BF) and .data/.bss start (0x20000100) on all 7 X5s.
X5_DIV_RAM = 0x200000FC

X5_CONFIGS = [
    {
        "name": "X5N",
        "file_off": 0x0A0000,
        "size": 0x8000,
        "cave_addr": 0x08009270,
        "ctrl_ram": 0x200002CC,
        "flash_rd": 0x20000560,
        "rx_buf": 0x20000304,
        "cam_conn": 0x20000137,
        "extra_zero_ram": [],
        "flash_pack": 0x08002CC4,
        "flash_pack_callers": [0x08005822, 0x0800651C],
        "flash_unpack": 0x08008B60,
        "flash_unpack_caller": 0x08005EC8,
        "flash_save_periodic": 0x0800580C,
        "nvic_reset": 0x080030D0,
        "parse_d0": 0x08008C7C,
        "parse_d0_caller": 0x08006F72,
        "app_init_tail_caller": 0x08007712,
        "app_init_tail_target": 0x08005BF8,
        "sleep_caller": 0x08008C52,
        "sleep_target": 0x080068B0,
        "sleep_timer_ram": 0x2000013A,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x20000184,
        "scal_fn": 0x08005C58,
        "cc_gpio_init": 0x08005134,
        "cc_strobe": 0x08008A70,
        "cc_delay": 0x08008758,
        "sp_delays": [0x080028CA, 0x080075C2],
        "btn_scan_target": 0x080051C8,
        "skip_calls": [
            (0x08008C4A, 0x08005F30),  # Nikon PA7 ready pulse
            (0x08005286, 0x08005850),  # Detached right-button long-press TTL<->M toggle
            (0x08006906, 0x080067D4),  # Pre-STOP PB0 camera EXTI0 wakeup setup
        ],
        "pa12_bypass": None,
        "pa_ana_mask": 0x0000FC00,  # PA5, PA6, PA7
        "pb_ana_mask": 0x00000003,  # PB0
        "pa_high_pin": None,
        "exti_mask": 0x0041,        # EXTI0 | EXTI6
        "nvic_icer": 0x02000020,    # IRQ5 (EXTI0_1) | IRQ25 (SPI1)
        "periph_cr1": (0x40013000, 0x40),  # SPI1 SPE
        "poll_d0": 0x08006F08,
        "wake_struct": 0x2000018F,
        "pa15_wake_beq": (0x08006A16, 0xD0E7),
    },
    {
        "name": "X5F",
        "file_off": 0x0A8000,
        "size": 0x8000,
        "cave_addr": 0x080097B0,
        "ctrl_ram": 0x200002C4,
        "flash_rd": 0x2000052C,
        "rx_buf": 0x2000045C,
        "cam_conn": 0x20000138,
        "extra_zero_ram": [],
        "flash_pack": 0x08002E28,
        "flash_pack_callers": [0x08005942, 0x08006984],
        "flash_unpack": 0x08008FF0,
        "flash_unpack_caller": 0x08005FA4,
        "flash_save_periodic": 0x0800592C,
        "nvic_reset": 0x080031F4,
        "parse_d0": 0x08009108,
        "parse_d0_caller": 0x08007242,
        "app_init_tail_caller": 0x08007616,
        "app_init_tail_target": 0x08005CD4,
        "sleep_caller": 0x080090DE,
        "sleep_target": 0x08006C2C,
        "sleep_timer_ram": 0x2000013C,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x20000184,
        "scal_fn": 0x08005D34,
        "cc_gpio_init": 0x08005240,
        "cc_strobe": 0x08008F00,
        "cc_delay": 0x08008BE6,
        "sp_delays": [0x08002872, 0x080074C6],
        "btn_scan_target": 0x080052D4,
        "skip_calls": [
            (0x08005392, 0x08005970),  # Detached right-button long-press TTL<->M toggle
            (0x08006C7E, 0x08006158),  # Pre-STOP PB0 camera EXTI0 wakeup setup
        ],
        "pa12_bypass": None,
        "pa_ana_mask": 0x0000FC00,  # PA5, PA6, PA7
        "pb_ana_mask": 0x00000003,  # PB0
        "pa_high_pin": None,
        "exti_mask": 0x0003,        # EXTI0 | EXTI1
        "nvic_icer": 0x02000020,    # IRQ5 | IRQ25
        "periph_cr1": (0x40013000, 0x40),
        "poll_d0": 0x080071D8,
        "wake_struct": 0x20000199,
        "pa15_wake_beq": (0x08006D8A, 0xD0E7),
    },
    {
        "name": "X5O",
        "file_off": 0x0B0000,
        "size": 0x8000,
        "cave_addr": 0x08008E70,
        "ctrl_ram": 0x200001FC,
        "flash_rd": 0x2000047C,
        "rx_buf": 0x200003FF,
        "cam_conn": 0x2000017F,
        "extra_zero_ram": [],
        "flash_pack": 0x08002E20,
        "flash_pack_callers": [0x08005896, 0x08005F70],
        "flash_unpack": 0x080086A4,
        "flash_unpack_caller": 0x08005EFC,
        "flash_save_periodic": 0x08005880,
        "nvic_reset": 0x08003240,
        "parse_d0": 0x080087C4,
        "parse_d0_caller": 0x08006842,
        "app_init_tail_caller": 0x08006C52,
        "app_init_tail_target": 0x08005C2C,
        "sleep_caller": 0x0800879A,
        "sleep_target": 0x08006218,
        "sleep_timer_ram": 0x20000182,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x200001CB,
        "scal_fn": 0x08005C8C,
        "cc_gpio_init": 0x080051BC,
        "cc_strobe": 0x080085B4,
        "cc_delay": 0x0800829A,
        "sp_delays": [0x0800283A, 0x08006AFA],
        "btn_scan_target": 0x08005250,
        "skip_calls": [
            (0x08008768, 0x080074D8),  # Olympus USART1/PA5 handshake poll
            (0x0800876C, 0x08007974),  # Olympus camera telemetry parser
            (0x0800530E, 0x080058C4),  # Detached right-button long-press TTL<->M toggle
            (0x08006274, 0x080077A4),  # Pre-STOP PA10 camera EXTI wakeup setup
        ],
        "pa12_bypass": None,
        "pa_ana_mask": 0x003C0C00,  # PA5, PA9, PA10
        "pb_ana_mask": 0x00000003,  # PB0
        "pa_high_pin": None,
        "exti_mask": 0x0000,
        "nvic_icer": 0x08000000,    # IRQ27 (USART1)
        "periph_cr1": (0x40013800, 0x01),  # USART1 UE
        "poll_d0": 0x080067D8,
        "wake_struct": 0x200001DF,
        "pa15_wake_beq": (0x0800637A, 0xD0E7),
    },
    {
        "name": "X5C",
        "file_off": 0x0B8000,
        "size": 0x9000,
        "cave_addr": 0x0800AB50,
        "ctrl_ram": 0x200001B8,
        "flash_rd": 0x200003DC,
        "rx_buf": 0x2000021A,
        "cam_conn": 0x20000156,
        "extra_zero_ram": [0x2000015D],
        "flash_pack": 0x08003350,
        "flash_pack_callers": [0x08005F62, 0x08006D98],
        "flash_unpack": 0x0800A3F4,
        "flash_unpack_caller": 0x080065B0,
        "flash_save_periodic": 0x08005F4C,
        "nvic_reset": 0x08003718,
        "parse_d0": 0x0800A574,
        "parse_d0_caller": 0x0800794A,
        "app_init_tail_caller": 0x080097DA,
        "app_init_tail_target": 0x080062E0,
        "sleep_caller": 0x0800A4E8,
        "sleep_target": 0x08007258,
        "sleep_timer_ram": 0x2000015A,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x2000019F,
        "scal_fn": 0x08006340,
        "cc_gpio_init": 0x0800587C,
        "cc_strobe": 0x0800A304,
        "cc_delay": 0x08009FEA,
        "sp_delays": [0x0800283A, 0x080096AA],
        "btn_scan_target": 0x08005910,
        "skip_calls": [
            (0x0800A4CA, 0x08006A28),  # Canon camera state poll
            (0x080059CE, 0x08005F90),  # Detached right-button long-press TTL<->M toggle
            (0x0800A4DC, 0x08006744),  # Canon camera-menu 2.4G group mode/power sync
            (0x080072AE, 0x080067E0),  # Pre-STOP PA9 camera EXTI wakeup setup
        ],
        "pa12_bypass": (0x0800352A, 0x080045C4, 0x2000015D),
        "pa_ana_mask": 0x030CFC00,  # PA5, PA6, PA7, PA9, PA12
        "pb_ana_mask": 0x00000000,
        "pa_high_pin": None,
        "exti_mask": 0x1200,        # EXTI9 | EXTI12
        "nvic_icer": 0x02000000,    # IRQ25 (SPI1)
        "periph_cr1": (0x40013000, 0x40),
        "poll_d0": 0x080078E0,
        "wake_struct": 0x200001B5,
        "pa15_wake_beq": (0x080073B4, 0xD0E7),
    },
    {
        "name": "X5S",
        "file_off": 0x0C1000,
        "size": 0xA000,
        "cave_addr": 0x0800BD70,
        "ctrl_ram": 0x20000350,
        "flash_rd": 0x20000690,
        "rx_buf": 0x20000378,
        "cam_conn": 0x2000011E,
        "extra_zero_ram": [0x2000015F, 0x20000176],
        "flash_pack": 0x080030D4,
        "flash_pack_callers": [0x080064FA, 0x08007B88],
        "flash_unpack": 0x0800B57C,
        "flash_unpack_caller": 0x08006AB8,
        "flash_save_periodic": 0x080064E4,
        "nvic_reset": 0x08003578,
        "parse_d0": 0x0800B7B4,
        "parse_d0_caller": 0x0800866C,
        "app_init_tail_caller": 0x08008C06,
        "app_init_tail_target": 0x080067DC,
        "sleep_caller": 0x0800B716,
        "sleep_target": 0x08007E78,
        "sleep_timer_ram": 0x20000122,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x2000016D,
        "scal_fn": 0x0800683C,
        "cc_gpio_init": 0x08005CD4,
        "cc_strobe": 0x0800B48C,
        "cc_delay": 0x0800B154,
        "sp_delays": [0x08002878, 0x08008A68],
        "btn_scan_target": 0x08005D68,
        "skip_calls": [
            (0x0800B70E, 0x08009FA8),  # Sony MI-shoe state machine / PA9=0 reconnect
            (0x08005E26, 0x08006528),  # Detached right-button long-press TTL<->M toggle
            (0x08007EF4, 0x08007DFC),  # Pre-STOP PA1 camera EXTI1 wakeup setup
        ],
        "pa12_bypass": None,
        "pa_ana_mask": 0x0000FC0C,  # PA1, PA5, PA6, PA7
        "pb_ana_mask": 0x00000000,
        "pa_high_pin": 9,           # PA9 = OUT HIGH -> disconnect Sony MI shoe!
        "exti_mask": 0x0003,        # EXTI0 | EXTI1
        "nvic_icer": 0x02000020,    # IRQ5 | IRQ25
        "periph_cr1": (0x40013000, 0x40),
        "poll_d0": 0x080085EC,
        "wake_struct": 0x2000018D,
        "pa15_wake_beq": (0x08007FFA, 0xD047),
    },
    {
        "name": "X5L",
        "file_off": 0x0CB000,
        "size": 0x8000,
        "cave_addr": 0x080092D0,
        "ctrl_ram": 0x200002BC,
        "flash_rd": 0x200004C8,
        "rx_buf": 0x20000454,
        "cam_conn": 0x2000013A,
        "extra_zero_ram": [],
        "flash_pack": 0x08002F2C,
        "flash_pack_callers": [0x08005B42, 0x080068F8],
        "flash_unpack": 0x08008BD8,
        "flash_unpack_caller": 0x080061F8,
        "flash_save_periodic": 0x08005B2C,
        "nvic_reset": 0x08003370,
        "parse_d0": 0x08008CF8,
        "parse_d0_caller": 0x0800731A,
        "app_init_tail_caller": 0x080076DA,
        "app_init_tail_target": 0x08005F38,
        "sleep_caller": 0x08008CCE,
        "sleep_target": 0x08006C84,
        "sleep_timer_ram": 0x20000140,
        "sleep_timer_32": True,
        "sleep_flag_ram": 0x2000029B,
        "scal_fn": 0x08005F88,
        "cc_gpio_init": 0x080053B0,
        "cc_strobe": 0x08008AE8,
        "cc_delay": 0x080087D0,
        "sp_delays": [0x08002872, 0x0800759E],
        "btn_scan_target": 0x08005444,
        "skip_calls": [
            (0x08008CC2, 0x08007820),  # Leica camera handshake poll
            (0x08005502, 0x08005B70),  # Detached right-button long-press TTL<->M toggle
            (0x08006CFE, 0x08006C34),  # Pre-STOP PA1 camera EXTI1 wakeup setup
        ],
        "pa12_bypass": None,
        "pa_ana_mask": 0x0000FC0C,  # PA1, PA5, PA6, PA7
        "pb_ana_mask": 0x0000000F,  # PB0, PB1
        "pa_high_pin": None,
        "exti_mask": 0x0003,        # EXTI0 | EXTI1
        "nvic_icer": 0x02000020,    # IRQ5 | IRQ25
        "periph_cr1": (0x40013000, 0x40),
        "poll_d0": 0x080072B0,
        "wake_struct": 0x200002B7,
        "pa15_wake_beq": (0x08006E4A, 0xD0D6),
    },
    {
        "name": "X5Cm_1",
        "file_off": 0x0D3000,
        "size": 0x9800,
        "cave_addr": 0x0800B030,
        "ctrl_ram": 0x200001B8,
        "flash_rd": 0x20000464,
        "rx_buf": 0x2000021A,
        "cam_conn": 0x20000156,
        "extra_zero_ram": [0x2000015D],
        "flash_pack": 0x08003350,
        "flash_pack_callers": [0x080060AE, 0x08006EBC],
        "flash_unpack": 0x0800A8CC,
        "flash_unpack_caller": 0x080066D4,
        "flash_save_periodic": 0x08006098,
        "nvic_reset": 0x08003720,
        "parse_d0": 0x0800AA50,
        "parse_d0_caller": 0x08007A46,
        "app_init_tail_caller": 0x080098E0,
        "app_init_tail_target": 0x08006404,
        "sleep_caller": 0x0800A9C4,
        "sleep_target": 0x0800737C,
        "sleep_timer_ram": 0x2000015A,
        "sleep_timer_32": False,
        "sleep_flag_ram": 0x2000019F,
        "scal_fn": 0x08006464,
        "cc_gpio_init": 0x08005970,
        "cc_strobe": 0x0800A7DC,
        "cc_delay": 0x0800A4C2,
        "sp_delays": [0x0800283A, 0x080097A6],
        "btn_scan_target": 0x08005A04,
        "skip_calls": [
            (0x0800A9A6, 0x08006B4C),  # Canon camera state poll
            (0x08005AC2, 0x080060DC),  # Detached right-button long-press TTL<->M toggle
            (0x0800A9B8, 0x08006868),  # Canon camera-menu 2.4G group mode/power sync
            (0x080073D2, 0x08006904),  # Pre-STOP PA9 camera EXTI wakeup setup
        ],
        "pa12_bypass": (0x0800352A, 0x080045CC, 0x2000015D),
        "pa_ana_mask": 0x030CFC00,  # PA5, PA6, PA7, PA9, PA12
        "pb_ana_mask": 0x00000000,
        "pa_high_pin": None,        # Keep PA14=0 so X5Cm_2 stays active as transparent AD-E1 bridge!
        "exti_mask": 0x1200,        # EXTI9 | EXTI12
        "nvic_icer": 0x02000000,    # IRQ25 (SPI1) only (keep USART2/X5Cm_2 untouched)
        "periph_cr1": (0x40013000, 0x40),
        "poll_d0": 0x080079DC,
        "wake_struct": 0x200001B5,
        "pa15_wake_beq": (0x080074B0, 0xD083),
    },
]

def emit_addr_from(base_reg: str, base_val: int, dst_reg: str, addr: int) -> list[str]:
    d = addr - base_val
    if 0 <= d <= 255:
        if dst_reg == base_reg:
            return [f"    adds {dst_reg}, #{d}"] if d else []
        if d <= 7:
            return [f"    adds {dst_reg}, {base_reg}, #{d}"]
        return [f"    mov {dst_reg}, {base_reg}", f"    adds {dst_reg}, #{d}"]
    return [f"    ldr {dst_reg}, =0x{addr:08x}"]


def emit_sram(dst_reg: str, addr: int) -> list[str]:
    d = addr - X5_DIV_RAM
    if 0 < d <= 255:
        return [f"    ldr {dst_reg}, =0x{X5_DIV_RAM:08x}", f"    adds {dst_reg}, #{d}"]
    return [f"    ldr {dst_reg}, =0x{addr:08x}"]


def emit_ldrb_from(base_reg: str, base_val: int, dst_reg: str, tmp_reg: str, addr: int) -> list[str]:
    d = addr - base_val
    if 0 <= d <= 31:
        return [f"    ldrb {dst_reg}, [{base_reg}, #{d}]"]
    if 0 < d <= 255:
        return [f"    movs {tmp_reg}, #{d}", f"    ldrb {dst_reg}, [{base_reg}, {tmp_reg}]"]
    return [f"    ldr {tmp_reg}, =0x{addr:08x}", f"    ldrb {dst_reg}, [{tmp_reg}]"]


def emit_strb_from(base_reg: str, base_val: int, src_reg: str, tmp_reg: str, addr: int) -> list[str]:
    d = addr - base_val
    if 0 <= d <= 31:
        return [f"    strb {src_reg}, [{base_reg}, #{d}]"]
    if 0 < d <= 255:
        return [f"    movs {tmp_reg}, #{d}", f"    strb {src_reg}, [{base_reg}, {tmp_reg}]"]
    return [f"    ldr {tmp_reg}, =0x{addr:08x}", f"    strb {src_reg}, [{tmp_reg}]"]


def emit_ldr_timer_from(base_reg: str, base_val: int, dst_reg: str, tmp_reg: str, addr: int, is_32: bool) -> list[str]:
    d = addr - base_val
    op = "ldr" if is_32 else "ldrh"
    if 0 < d <= 255:
        return [f"    movs {tmp_reg}, #{d}", f"    {op} {dst_reg}, [{base_reg}, {tmp_reg}]"]
    return [f"    ldr {tmp_reg}, =0x{addr:08x}", f"    {op} {dst_reg}, [{tmp_reg}]"]


def generate_x5_asm(cfg: dict) -> tuple[str, dict]:
    sc_ram = cfg["ctrl_ram"] + 3
    lines = [
        ".syntax unified",
        ".thumb",
        "",
        "@ --- sc_apply_if_on / sc_apply_disable: silence camera handshake pins & peripherals ---",
        ".global sc_apply_if_on",
        ".thumb_func",
        "sc_apply_if_on:",
        f"    ldr r0, =0x{sc_ram:08x}",
        "    ldrb r0, [r0]",
        "    cmp r0, #0",
        "    beq .Ldis_ret",
        ".global sc_apply_disable",
        ".thumb_func",
        "sc_apply_disable:",
        "    movs r0, #0",
        *emit_sram("r1", cfg["cam_conn"]),
        "    strb r0, [r1]",
    ]
    cur = cfg["cam_conn"]
    for zaddr in cfg["extra_zero_ram"]:
        d = zaddr - cur
        if 0 <= d <= 31:
            lines.append(f"    strb r0, [r1, #{d}]")
        elif 0 < d <= 255:
            lines += [f"    adds r1, #{d}", "    strb r0, [r1]"]
            cur = zaddr
        else:
            lines += [f"    ldr r1, =0x{zaddr:08x}", "    strb r0, [r1]"]
            cur = zaddr

    # Disable NVIC camera IRQs
    if cfg["nvic_icer"]:
        lines += [
            "    ldr r1, =0xe000e180",
            f"    ldr r2, =0x{cfg['nvic_icer']:08x}",
            "    str r2, [r1]",
        ]

    # Disable camera EXTI lines & clear pending (NEVER touch EXTI11 PA11!)
    if cfg["exti_mask"]:
        assert (cfg["exti_mask"] & (1 << 11)) == 0, "NEVER mask EXTI11!"
        lines += ["    ldr r1, =0x40010400"]
        if cfg["exti_mask"] <= 0xFF:
            lines.append(f"    movs r2, #0x{cfg['exti_mask']:x}")
        else:
            lines.append(f"    ldr r2, =0x{cfg['exti_mask']:08x}")
        lines += [
            "    ldr r3, [r1]",
            "    bics r3, r2",
            "    str r3, [r1]",
            "    str r2, [r1, #0x14]",
        ]

    # Disable primary camera peripheral (SPI1 or USART1)
    p1_addr, p1_bit = cfg["periph_cr1"]
    lines += [
        f"    ldr r1, =0x{p1_addr:08x}",
        "    ldr r2, [r1]",
        f"    movs r3, #0x{p1_bit:x}",
        "    bics r2, r3",
        "    str r2, [r1]",
    ]

    # Float GPIOA camera pins (MODER=11 Analog, PUPDR=00 None)
    if cfg["pa_ana_mask"]:
        assert (cfg["pa_ana_mask"] & (3 << 22)) == 0, "NEVER touch PA11!"
        lines += [
            "    movs r1, #9",
            "    lsls r1, r1, #27",
            f"    ldr r2, =0x{cfg['pa_ana_mask']:08x}",
            "    ldr r3, [r1]",
            "    orrs r3, r2",
            "    str r3, [r1]",
            "    ldr r3, [r1, #0xc]",
            "    bics r3, r2",
            "    str r3, [r1, #0xc]",
        ]

    # Drive PA_HIGH_PIN HIGH output if configured (Sony PA9 MI-shoe disconnect)
    if cfg["pa_high_pin"] is not None:
        pin = cfg["pa_high_pin"]
        if not cfg["pa_ana_mask"]:
            lines += ["    movs r1, #9", "    lsls r1, r1, #27"]
        lines += [
            "    movs r2, #1",
            f"    lsls r2, r2, #{pin}",
            "    str r2, [r1, #0x18]",   # BSRR set HIGH before output mode
            "    movs r2, #3",
            f"    lsls r2, r2, #{2 * pin}",
            "    ldr r3, [r1]",
            "    bics r3, r2",
            "    movs r0, #1",
            f"    lsls r0, r0, #{2 * pin}",
            "    orrs r3, r0",
            "    str r3, [r1]",
            "    ldr r3, [r1, #0xc]",
            "    bics r3, r2",
            "    str r3, [r1, #0xc]",
        ]

    # Float GPIOB camera pins (MODER=11 Analog, PUPDR=00 None)
    if cfg["pb_ana_mask"]:
        lines += [
            "    ldr r1, =0x48000400",
            f"    movs r2, #0x{cfg['pb_ana_mask']:x}",
            "    ldr r3, [r1]",
            "    orrs r3, r2",
            "    str r3, [r1]",
            "    ldr r3, [r1, #0xc]",
            "    bics r3, r2",
            "    str r3, [r1, #0xc]",
        ]

    lines += [
        ".Ldis_ret:",
        "    bx lr",
        "",
        "@ --- hook_flash_pack: store sc_ram (0xA4..0xA7) directly in buf[5] when SC ON ---",
        "@   sc_ram (ctrl_ram+3) holds clean config byte: 0x00=SC OFF, 0xA4=OFF, 0xA5=30m, 0xA6=60m, 0xA7=90m",
        "@   X5_DIV_RAM (0x200000FC) holds SC sleep prescaler counter",
        ".global hook_flash_pack",
        ".thumb_func",
        "hook_flash_pack:",
        "    push {r4, lr}",
        "    mov r4, r0",
        "    bl fn_orig_flash_pack",
        f"    ldr r0, =0x{sc_ram:08x}",
        "    ldrb r0, [r0]",
        "    cmp r0, #0",
        "    beq .Lfp_done",
        "    strb r0, [r4, #5]",
        ".Lfp_done:",
        "    pop {r4, pc}",
        "",
        "@ --- hook_flash_unpack: zero X5_DIV_RAM and restore sc_ram from flash_rd[5] in 0xA4..0xA7 ---",
        ".global hook_flash_unpack",
        ".thumb_func",
        "hook_flash_unpack:",
        "    push {r4, lr}",
        "    bl fn_orig_flash_unpack",
        "    movs r2, #0",
        f"    ldr r1, =0x{X5_DIV_RAM:08x}",
        "    strb r2, [r1]",
        f"    ldr r0, =0x{cfg['flash_rd']:08x}",
        "    ldrb r0, [r0, #5]",
        "    lsrs r1, r0, #2",
        "    cmp r1, #0x29",
        "    bne .Lfu_st",
        "    mov r2, r0",
        ".Lfu_st:",
        f"    ldr r1, =0x{sc_ram:08x}",
        "    strb r2, [r1]",
        "    pop {r4, pc}",
        "",
        "@ --- hook_app_init_tail: apply SC disable right after boot init ---",
        ".global hook_app_init_tail",
        ".thumb_func",
        "hook_app_init_tail:",
        "    push {r4, lr}",
        "    bl fn_orig_app_init_tail",
        "    bl sc_apply_if_on",
        "    pop {r4, pc}",
        "",
        "@ --- hook_sleep: sync SC auto-sleep + live 0xD0 probe on dock wake ---",
        "@   Auto Off 0=OFF (never), 1=30m (div 60), 2=60m (div 120), 3=90m (div 180)",
        ".global hook_sleep",
        ".thumb_func",
        "hook_sleep:",
        "    push {r4, r5, r6, lr}",
        f"    ldr r6, =0x{X5_DIV_RAM:08x}",
        "    movs r4, #0",
        *emit_ldrb_from("r6", X5_DIV_RAM, "r0", "r1", cfg["sleep_flag_ram"]),
        "    cmp r0, #0",
        "    bne .Lslp_flag",
        *emit_ldr_timer_from("r6", X5_DIV_RAM, "r2", "r0", cfg["sleep_timer_ram"], cfg["sleep_timer_32"]),
        "    ldr r3, =0x1770",
        "    cmp r2, r3",
        "    bhs .Lslp_will",
        f"    ldr r0, =0x{sc_ram:08x}",
        "    ldrb r1, [r0]",
        "    cmp r1, #0",
        "    beq .Lslp_chk_next",
        "    movs r0, #3",
        "    ands r1, r0",
        "    adr r0, .Lsc_divs",
        "    ldrb r1, [r0, r1]",
        "    cmp r1, #0",
        "    beq .Lslp_ret",
        "    ldrb r0, [r6]",
        "    adds r0, r0, #1",
        "    cmp r0, r1",
        "    blo .Lslp_div_st",
        "    strb r4, [r6]",
        "    b .Lslp_chk_next",
        ".Lslp_div_st:",
        "    strb r0, [r6]",
        "    b .Lslp_ret",
        ".Lslp_chk_next:",
        "    adds r2, r2, #1",
        "    nop" if cfg["sleep_timer_32"] else "    uxth r2, r2",
        "    cmp r2, r3",
        "    blo .Lslp_call",
        ".Lslp_will:",
        "    movs r0, #1",
        ".Lslp_flag:",
        "    mov r4, r0",
        ".Lslp_call:",
        "    bl fn_orig_sleep",
        "    cmp r4, #0",
        "    beq .Lslp_ret",
        "    strb r4, [r6]",
        *emit_addr_from("r6", X5_DIV_RAM, "r0", cfg["wake_struct"]),
        "    ldrb r1, [r0, #1]",
        "    ldrb r2, [r0, #2]",
        "    orrs r1, r2",
        "    beq .Lslp_woke",
        "    movs r4, #80",
        "    movs r5, #2",
        ".Lprobe_loop:",
        "    ldr r0, =0x40003000",
        "    ldr r1, =0x0000aaaa",
        "    str r1, [r0]",
        "    movs r0, #0xb0",
        "    lsls r0, r0, #8",
        "    bl fn_cc_delay",
        "    ldr r0, =0x48000400",
        "    ldr r0, [r0, #0x10]",
        "    lsls r0, r0, #23",
        "    bpl .Lprobe_pb8_low",
        "    subs r5, r5, #1",
        "    beq .Lprobe_resleep",
        "    b .Lprobe_next",
        ".Lprobe_pb8_low:",
        "    movs r5, #2",
        "    bl fn_poll_d0",
        "    cmp r0, #0",
        "    beq .Lslp_woke",
        ".Lprobe_next:",
        "    subs r4, r4, #1",
        "    bne .Lprobe_loop",
        ".Lprobe_resleep:",
        "    ldrb r4, [r6]",
        *emit_strb_from("r6", X5_DIV_RAM, "r4", "r1", cfg["sleep_flag_ram"]),
        "    b .Lslp_call",
        ".Lslp_woke:",
        "    movs r0, #0",
        "    strb r0, [r6]",
        "    bl fn_cc_gpio_init",      # restore CC2500 SPI pins (PB15=LOW, PF6=IN pull-down)
        "    movs r0, #0x36",           # SIDLE #1: trigger XOSC wakeup from SPWD safely
        "    bl fn_cc_strobe",
        "    movs r0, #0x7d",
        "    lsls r0, r0, #3",          # 1000 loops (~1.06ms >> 250us max CC2500 XOSC startup)
        "    bl fn_cc_delay",
        "    movs r0, #0x36",           # SIDLE #2: guaranteed IDLE with XOSC ready
        "    bl fn_cc_strobe",
        "    bl fn_scal",
        "    bl sc_apply_if_on",
        ".Lslp_ret:",
        "    pop {r4, r5, r6, pc}",
        "",
        "@ --- hook_parse_d0: read & strip rx_buf[4] bits 7:5 (SC + iT32 Auto Off), persist & apply ---",
        ".global hook_parse_d0",
        ".thumb_func",
        "hook_parse_d0:",
        "    push {r4, r5, r6, lr}",
        f"    ldr r0, =0x{cfg['rx_buf']:08x}",
        "    ldrb r1, [r0, #4]",
        "    lsrs r4, r1, #5",          # r4 = 0..3 (SC OFF) or 4..7 (SC ON + auto_off 0..3)
        "    movs r2, #0x1f",
        "    ands r1, r2",
        "    strb r1, [r0, #4]",        # strip bits 7:5 before stock ParseD0!
        "    cmp r4, #4",
        "    blo .Ld0_new_off",
        "    adds r4, #0xa0",           # new_sc = 0xA4..0xA7
        "    b .Ld0_cmp",
        ".Ld0_new_off:",
        "    movs r4, #0",              # new_sc = 0x00
        ".Ld0_cmp:",
        f"    ldr r5, =0x{sc_ram:08x}",
        "    ldrb r6, [r5]",            # r6 = old_sc (0x00 or 0xA4..0xA7)
        "    cmp r4, r6",
        "    beq .Ld0_call",
        "    strb r4, [r5]",
        "    movs r0, #0",
        f"    ldr r1, =0x{X5_DIV_RAM:08x}",
        "    strb r0, [r1]",            # reset div_ram
        "    subs r0, r5, #3",
        "    movs r1, #0x65",
        "    strb r1, [r0]",            # trigger immediate FlashSavePeriodic
        "    bl fn_flash_save_periodic",
        "    cmp r4, #0",
        "    beq .Ld0_off",
        "    cmp r6, #0",
        "    bne .Ld0_call",            # SC -> SC (Auto Off changed only): already disabled
        "    bl sc_apply_disable",      # 0 -> SC: disconnect immediately
        "    b .Ld0_call",
        ".Ld0_off:",
        "    bl fn_nvic_reset",         # SC -> 0: clean 20ms soft reset to stock TTL
        ".Ld0_call:",
        "    bl fn_orig_parse_d0",
        "    pop {r4, r5, r6, pc}",
    ]

    externs = {
        "fn_orig_flash_pack": cfg["flash_pack"],
        "fn_orig_flash_unpack": cfg["flash_unpack"],
        "fn_orig_app_init_tail": cfg["app_init_tail_target"],
        "fn_orig_sleep": cfg["sleep_target"],
        "fn_cc_gpio_init": cfg["cc_gpio_init"],
        "fn_cc_strobe": cfg["cc_strobe"],
        "fn_cc_delay": cfg["cc_delay"],
        "fn_scal": cfg["scal_fn"],
        "fn_flash_save_periodic": cfg["flash_save_periodic"],
        "fn_nvic_reset": cfg["nvic_reset"],
        "fn_orig_parse_d0": cfg["parse_d0"],
        "fn_poll_d0": cfg["poll_d0"],
    }

    # Optional main-loop skip guards
    for idx, (caller, target) in enumerate(cfg["skip_calls"]):
        sym_ext = f"fn_skip_{idx}"
        externs[sym_ext] = target
        lines += [
            "",
            f".global hook_skip_{idx}",
            ".thumb_func",
            f"hook_skip_{idx}:",
            "    push {r4, lr}",
            f"    ldr r0, =0x{sc_ram:08x}",
            "    ldrb r0, [r0]",
            "    cmp r0, #0",
            f"    bne .Lsk_ret_{idx}",
            f"    bl {sym_ext}",
            f".Lsk_ret_{idx}:",
            "    pop {r4, pc}",
        ]

    # Optional Canon PA12 bypass in EXTI4_15
    if cfg["pa12_bypass"]:
        _, orig_read_fn, flag_15d = cfg["pa12_bypass"]
        externs["fn_orig_pa12_read"] = orig_read_fn
        lines += [
            "",
            ".global hook_pa12_bypass",
            ".thumb_func",
            "hook_pa12_bypass:",
            "    push {r2, lr}",
            f"    ldr r2, =0x{sc_ram:08x}",
            "    ldrb r2, [r2]",
            "    cmp r2, #0",
            "    beq .Lpa12_orig",
            "    movs r0, #0",
            *emit_sram("r2", flag_15d),
            "    strb r0, [r2]",
            "    movs r0, #1",
            "    pop {r2, pc}",
            ".Lpa12_orig:",
            "    bl fn_orig_pa12_read",
            "    pop {r2, pc}",
        ]

    lines += ["", ".ltorg", ".balign 4", ".Lsc_divs:", "    .byte 0, 60, 120, 180", ""]
    return "\n".join(lines), externs


def patch_bl(img: bytearray, addr: int, expected_target: int, new_target: int, desc: str):
    off = addr - X5_BASE
    exp = encode_thumb_bl(addr, expected_target)
    got = bytes(img[off: off + 4])
    assert got == exp, f"[{desc}] BL mismatch at 0x{addr:08x}: exp {exp.hex()} (->0x{expected_target:08x}), got {got.hex()}"
    new_b = encode_thumb_bl(addr, new_target)
    img[off: off + 4] = new_b


def patch_one_x5(img: bytearray, cfg: dict):
    name = cfg["name"]
    assert len(img) == cfg["size"]
    cave_off = cfg["cave_addr"] - X5_BASE
    free_avail = cfg["size"] - cave_off
    assert all(b == 0xFF for b in img[cave_off:]), f"{name}: cave region 0x{cfg['cave_addr']:08x} not 0xFF!"

    cc_gpio_off = cfg["cc_gpio_init"] - X5_BASE
    cc_strb_off = cfg["cc_strobe"] - X5_BASE
    cc_dly_off = cfg["cc_delay"] - X5_BASE
    assert bytes(img[cc_gpio_off: cc_gpio_off + 4]) == b"\x70\xb5\x20\x4c", f"{name} cc_gpio_init prologue mismatch"
    assert bytes(img[cc_strb_off: cc_strb_off + 4]) == b"\x10\xb5\x04\x46", f"{name} cc_strobe prologue mismatch"
    assert bytes(img[cc_dly_off: cc_dly_off + 4]) == b"\x40\x1e\x80\xb2", f"{name} cc_delay prologue mismatch"

    asm_src, externs = generate_x5_asm(cfg)
    code, syms = assemble_thumb(asm_src, cfg["cave_addr"], externs, "thumbv6m-none-eabi")
    assert len(code) <= free_avail, f"{name}: cave overflow ({len(code)}B > {free_avail}B)!"
    img[cave_off: cave_off + len(code)] = code

    # Apply all BL call-site patches
    for c in cfg["flash_pack_callers"]:
        patch_bl(img, c, cfg["flash_pack"], syms["hook_flash_pack"], f"{name} FlashPack")
    patch_bl(img, cfg["flash_unpack_caller"], cfg["flash_unpack"], syms["hook_flash_unpack"], f"{name} FlashUnpack")
    patch_bl(img, cfg["app_init_tail_caller"], cfg["app_init_tail_target"], syms["hook_app_init_tail"], f"{name} AppInit")
    patch_bl(img, cfg["sleep_caller"], cfg["sleep_target"], syms["hook_sleep"], f"{name} Sleep")
    patch_bl(img, cfg["parse_d0_caller"], cfg["parse_d0"], syms["hook_parse_d0"], f"{name} ParseD0")

    # Fix spurious wake when PA15==0 on a powered-off iT32 during post-WFI pin check
    pa15_addr, pa15_exp = cfg["pa15_wake_beq"]
    assert (pa15_exp & 0xFF00) == 0xD000, f"[{name}] Expected BEQ opcode at 0x{pa15_addr:08x}, got 0x{pa15_exp:04x}"
    pa15_off = pa15_addr - X5_BASE
    got_pa15 = struct.unpack_from("<H", img, pa15_off)[0]
    assert got_pa15 == pa15_exp, f"[{name} PA15Wake] mismatch at 0x{pa15_addr:08x}: exp 0x{pa15_exp:04x}, got 0x{got_pa15:04x}"
    imm8 = pa15_exp & 0xFF
    if imm8 >= 128:
        imm8 -= 256
    struct.pack_into("<H", img, pa15_off, 0xE000 | (imm8 & 0x7FF))

    for idx, (caller, target) in enumerate(cfg["skip_calls"]):
        patch_bl(img, caller, target, syms[f"hook_skip_{idx}"], f"{name} Skip{idx}")
    if cfg["pa12_bypass"]:
        caller, orig_read_fn, _ = cfg["pa12_bypass"]
        patch_bl(img, caller, orig_read_fn, syms["hook_pa12_bypass"], f"{name} PA12Bypass")

    # Reliability patch (all 7 X5 firmwares):
    # Widen 0xB1 -> 0xC2 inter-packet gap: 500 loops (~0.53ms) -> 2496 loops (~2.65ms)
    for d_addr in cfg["sp_delays"]:
        d_off = d_addr - X5_BASE
        assert bytes(img[d_off: d_off + 4]) == b"\xff\x20\xf5\x30", f"{name} SP delay mismatch at 0x{d_addr:08x}"
        img[d_off: d_off + 4] = b"\x9c\x20\x00\x01"  # movs r0, #0x9c; lsls r0, r0, #4 (= 2496)

    print(f"  {name:7s}: cave 0x{cfg['cave_addr']:08x}..0x{cfg['cave_addr']+len(code):08x} ({len(code):3d}B / {free_avail:4d}B free, margin={free_avail-len(code):4d}B) OK!")
    return syms


def patch_all_x5(full_fw: bytearray):
    all_syms = {}
    for cfg in X5_CONFIGS:
        off = cfg["file_off"]
        sz = cfg["size"]
        img = bytearray(full_fw[off: off + sz])
        all_syms[cfg["name"]] = patch_one_x5(img, cfg)
        full_fw[off: off + sz] = img
    return all_syms


if __name__ == "__main__":
    stock_path = Path(sys.argv[1]) if len(sys.argv) > 1 else SCRIPT_DIR.parent / "stock" / "iT32_V1.18.bin"
    orig = stock_path.read_bytes()
    buf = bytearray(orig)
    syms = patch_all_x5(buf)
    out_dir = SCRIPT_DIR.parent / "x5_patched"
    out_dir.mkdir(parents=True, exist_ok=True)
    for cfg in X5_CONFIGS:
        off, sz = cfg["file_off"], cfg["size"]
        (out_dir / f"{cfg['name']}.bin").write_bytes(buf[off: off + sz])
    print(f"All 7 X5 firmwares patched and exported to {out_dir}!")
