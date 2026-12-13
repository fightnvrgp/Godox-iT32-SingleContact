#!/usr/bin/env python3
"""Minimal deterministic ARM Thumb / Thumb-2 assembler & ELF32 relocator using clang."""
import os
import shutil
import struct
import subprocess
import tempfile


def encode_thumb_bl(pc: int, target: int) -> bytes:
    """Encode 32-bit Thumb/Thumb-2 BL (works on both Cortex-M0 and Cortex-M4)."""
    diff = (target & ~1) - (pc + 4)
    if diff < -(1 << 24) or diff >= (1 << 24) or (diff & 1):
        raise ValueError(f"BL out of range: pc=0x{pc:08x} target=0x{target:08x} diff={diff}")
    s = (diff >> 24) & 1
    i1 = (diff >> 23) & 1
    i2 = (diff >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (diff >> 12) & 0x3FF
    imm11 = (diff >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def encode_thumb2_bw(pc: int, target: int) -> bytes:
    """Encode 32-bit Thumb-2 B.W (Cortex-M3/M4/M7 only, NOT Cortex-M0)."""
    diff = (target & ~1) - (pc + 4)
    if diff < -(1 << 24) or diff >= (1 << 24) or (diff & 1):
        raise ValueError(f"B.W out of range: pc=0x{pc:08x} target=0x{target:08x} diff={diff}")
    s = (diff >> 24) & 1
    i1 = (diff >> 23) & 1
    i2 = (diff >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (diff >> 12) & 0x3FF
    imm11 = (diff >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def assemble_thumb(asm_src: str, base_addr: int, extern_syms: dict, target_triple: str = "thumbv7em-none-eabi"):
    """Assemble GNU ARM Thumb assembly into raw bytes relocated to base_addr.

    Returns (code_bytes, sym_addrs_dict) where sym_addrs_dict maps every defined
    label in .text to its final address (even address; callers add +1 if Thumb pointer needed).
    """
    clang = shutil.which("clang") or "/usr/bin/clang"
    with tempfile.TemporaryDirectory() as td:
        s_path = os.path.join(td, "code.s")
        o_path = os.path.join(td, "code.o")
        with open(s_path, "w") as f:
            f.write(asm_src)
        cmd = [clang, f"--target={target_triple}", "-mthumb", "-c", s_path, "-o", o_path]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"clang failed:\n{res.stderr}\n{res.stdout}")
        elf = open(o_path, "rb").read()

    # Parse ELF32 LE headers
    e_shoff, _, _, _, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<IIIHHHH", elf, 32)
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh = struct.unpack_from("<IIIIIIIIII", elf, off)
        sections.append({
            "name_off": sh[0], "type": sh[1], "flags": sh[2], "addr": sh[3],
            "offset": sh[4], "size": sh[5], "link": sh[6], "info": sh[7],
            "addralign": sh[8], "entsize": sh[9],
        })
    shstr = elf[sections[e_shstrndx]["offset"]: sections[e_shstrndx]["offset"] + sections[e_shstrndx]["size"]]

    def get_cstr(buf, idx):
        end = buf.find(b"\x00", idx)
        return buf[idx:end].decode("utf-8", errors="replace")

    sec_by_name = {}
    for idx, s in enumerate(sections):
        s["name"] = get_cstr(shstr, s["name_off"])
        s["index"] = idx
        sec_by_name[s["name"]] = s

    text_sec = sec_by_name[".text"]
    code = bytearray(elf[text_sec["offset"]: text_sec["offset"] + text_sec["size"]])

    symtab = sec_by_name[".symtab"]
    strtab = sections[symtab["link"]]
    strbuf = elf[strtab["offset"]: strtab["offset"] + strtab["size"]]

    syms = []
    sym_addrs = {}
    n_syms = symtab["size"] // symtab["entsize"]
    for i in range(n_syms):
        so = symtab["offset"] + i * symtab["entsize"]
        st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack_from("<IIIBBH", elf, so)
        name = get_cstr(strbuf, st_name)
        st_type = st_info & 0xF
        syms.append((name, st_value, st_type, st_shndx))
        if st_shndx == text_sec["index"] and name and not name.startswith("$"):
            sym_addrs[name] = base_addr + (st_value & ~1)

    # Apply relocations from .rel.text (SHT_REL = 9)
    rel_sec = sec_by_name.get(".rel.text")
    if rel_sec:
        n_rel = rel_sec["size"] // rel_sec["entsize"]
        for i in range(n_rel):
            ro = rel_sec["offset"] + i * rel_sec["entsize"]
            r_offset, r_info = struct.unpack_from("<II", elf, ro)
            r_sym = r_info >> 8
            r_type = r_info & 0xFF
            sname, sval, stype, sshndx = syms[r_sym]
            if sshndx == text_sec["index"]:
                S = base_addr + sval
            elif sshndx == 0:  # SHN_UNDEF -> external symbol
                if sname not in extern_syms:
                    raise KeyError(f"Unresolved external symbol: {sname}")
                S = extern_syms[sname]
            else:
                raise RuntimeError(f"Unsupported section {sshndx} for symbol {sname}")

            P = base_addr + r_offset
            if r_type == 10:  # R_ARM_THM_CALL (BL)
                code[r_offset:r_offset + 4] = encode_thumb_bl(P, S)
            elif r_type == 30:  # R_ARM_THM_JUMP24 (B.W)
                code[r_offset:r_offset + 4] = encode_thumb2_bw(P, S)
            elif r_type == 2:  # R_ARM_ABS32
                addend = struct.unpack_from("<I", code, r_offset)[0]
                struct.pack_into("<I", code, r_offset, (S + addend) & 0xFFFFFFFF)
            elif r_type == 47 or r_type == 48:  # R_ARM_THM_MOVW_ABS_NC / MOVT_ABS
                raise NotImplementedError(f"Use literal pools (.word) instead of MOVW/MOVT for {sname}")
            else:
                raise NotImplementedError(f"Unsupported relocation type {r_type} for {sname} at +0x{r_offset:x}")

    return bytes(code), sym_addrs
