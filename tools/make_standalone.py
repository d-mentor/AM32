#!/usr/bin/env python3
"""
Generate a merged standalone HEX file combining the real AM32 L431 PA2 V20 bootloader
(at 0x08000000) with the application HEX (at 0x08001000 for PWM/DShot or 0x08004000 for CAN).

If the official AM32 BL_UPDATER HEX files are present in tools/:
  - tools/AM32_L431_BL_UPDATER_PA2_V20.hex     -> extracts real 4KB PA2 V20 bootloader (0x08000000..0x08000FFF)
  - tools/AM32_L431_BL_UPDATER_PA2_CAN_V20.hex -> extracts real PA2 CAN V20 bootloader (0x08000000..0x080037FF)
Otherwise falls back to a minimal 24-byte jump stub.
"""

import os
import sys
import struct

DEVINFO_MAGIC = struct.pack("<II", 0x5925E3DA, 0x4EB863D9)


def load_hex_bytes(path):
    hi = 0
    mem = {}
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line.startswith(":"):
                continue
            ll = int(line[1:3], 16)
            addr = int(line[3:7], 16)
            rt = int(line[7:9], 16)
            if rt == 4:
                hi = int(line[9:13], 16) << 16
            elif rt == 0:
                for i in range(ll):
                    mem[hi + addr + i] = int(line[9 + i * 2 : 11 + i * 2], 16)
    if not mem:
        return 0, b""
    base = min(mem)
    end = max(mem) + 1
    return base, bytes(mem.get(a, 0xFF) for a in range(base, end))


def extract_real_bootloader(app_addr):
    script_dir = os.path.dirname(os.path.abspath(__file__))

    if app_addr == 0x08001000:
        updater_path = os.path.join(script_dir, "AM32_L431_BL_UPDATER_PA2_V20.hex")
        if os.path.exists(updater_path):
            base, buf = load_hex_bytes(updater_path)
            if base == 0x08000000 and len(buf) <= 0x1000:
                return buf, updater_path
            # Extract embedded 4KB bootloader payload from BL_UPDATER app
            magic_pos = buf.find(DEVINFO_MAGIC)
            if magic_pos >= 0xFE0:
                bl_start = magic_pos - 0xFE0
                bl = buf[bl_start : bl_start + 0x1000]
                if len(bl) == 0x1000:
                    return bl, updater_path
    elif app_addr == 0x08004000:
        updater_path = os.path.join(script_dir, "AM32_L431_BL_UPDATER_PA2_CAN_V20.hex")
        if os.path.exists(updater_path):
            base, buf = load_hex_bytes(updater_path)
            if base == 0x08000000 and len(buf) <= 0x4000:
                return buf, updater_path
            # Find embedded CAN bootloader vector table (SP in RAM, Reset in 0x08000000..0x08003FFF)
            for off in range(4, len(buf) - 8, 4):
                sp, rst = struct.unpack_from("<II", buf, off)
                if 0x20001000 <= sp <= 0x20010000 and 0x08000000 <= rst < 0x08004000 and (rst & 1):
                    bl = buf[off:]
                    if len(bl) <= 0x4000:
                        return bl, updater_path

    return None, None


def create_stub_bin(app_addr):
    sp_val = 0x20010000
    reset_val = 0x08000009
    insns = bytearray()
    insns += struct.pack("<II", sp_val, reset_val)
    insns += struct.pack("<H", 0x4802)
    insns += struct.pack("<H", 0x6801)
    insns += struct.pack("<H", 0x468D)
    insns += struct.pack("<H", 0x6841)
    insns += struct.pack("<H", 0x4708)
    insns += struct.pack("<H", 0xBF00)
    insns += struct.pack("<I", app_addr)
    return bytes(insns)


def bin_to_hex_records(bin_data, base_addr):
    lines = []
    hi_addr = (base_addr >> 16) & 0xFFFF
    ext_rec = f":02000004{hi_addr:04X}"
    chk = (-(0x02 + 0x04 + (hi_addr >> 8) + (hi_addr & 0xFF))) & 0xFF
    lines.append(f"{ext_rec}{chk:02X}\n")

    for offset in range(0, len(bin_data), 16):
        chunk = bin_data[offset : offset + 16]
        rec_addr = (base_addr + offset) & 0xFFFF
        rec_len = len(chunk)
        data_hex = "".join(f"{b:02X}" for b in chunk)
        chk = rec_len + (rec_addr >> 8) + (rec_addr & 0xFF) + sum(chunk)
        chk = (-chk) & 0xFF
        lines.append(f":{rec_len:02X}{rec_addr:04X}00{data_hex}{chk:02X}\n")

    return lines


def create_default_eeprom_bin(is_can):
    """Build 192-byte NES 80A (MM8071 160KV, 42-pole) default EEPROM image.
    Byte 0 = 0x01 is required so the real AM32 V20 bootloader jumps to the app after a full chip erase.
    """
    ee = bytearray(192)
    ee[0] = 1     # reserved_0 (valid EEPROM marker for AM32 bootloader)
    ee[1] = 4     # eeprom_version (EEPROM_VERSION)
    ee[3] = 2     # version.major
    ee[4] = 22    # version.minor
    ee[5] = 15    # max_ramp (Duty ramp rate 15 = 1.5%/ms)
    ee[6] = 1     # minimum_duty_cycle = 1
    ee[7] = 1     # disable_stick_calibration = 1
    ee[8] = 10    # absolute_voltage_cutoff
    ee[9] = 100   # current_P
    ee[10] = 0    # current_I
    ee[11] = 100  # current_D
    ee[14] = 0    # demag_comp = 0 (보호 제거)
    ee[20] = 0    # comp_pwm = 0 (상보 PWM OFF)
    ee[21] = 0    # variable_pwm = 0 (고정 20kHz)
    ee[22] = 0    # stuck_rotor_protection = 0
    ee[23] = 26   # advance_level = 26 (15.0도)
    ee[24] = 20   # pwm_frequency = 20 kHz
    ee[25] = 50   # startup_power = 50
    ee[26] = 4    # motor_kv = 4 (180KV, 160KV 최근접)
    ee[27] = 42   # motor_poles = 42폴
    ee[29] = 0    # stall_protection = 0
    ee[30] = 5    # beep_volume = 5
    ee[32] = 175  # servo.low_threshold (1100us)
    ee[33] = 75   # servo.high_threshold (1900us)
    ee[34] = 126  # servo.neutral (1500us)
    ee[35] = 50   # servo.dead_band
    ee[36] = 0    # low_voltage_cut_off = 0
    ee[37] = 80   # low_cell_volt_cutoff (3.30V, 비활성)
    ee[40] = 5    # sine_mode_changeover_thottle_level
    ee[41] = 10   # drag_brake_strength
    ee[42] = 10   # driving_brake_strength (10 = 데드타임 오버라이드 없음)
    ee[43] = 255  # limits.temperature = 255 (온도 보호 제거)
    ee[44] = 40   # limits.current = 40 (80A)
    ee[45] = 5    # sine_mode_power
    ee[46] = 5 if is_can else 0  # input_type: DRONECAN_IN (5) for CAN, AUTO_IN (0) otherwise
    ee[47] = 0    # auto_advance = 0
    ee[179] = 10  # can.telem_rate
    ee[180] = 1   # can.require_zero_throttle
    return bytes(ee)


def merge_hex(app_hex_path, out_hex_path, app_addr):
    bl_data, bl_src = extract_real_bootloader(app_addr)
    if bl_data is not None:
        bl_label = f"REAL AM32 bootloader ({len(bl_data)}B from {os.path.basename(bl_src)})"
    else:
        bl_data = create_stub_bin(app_addr)
        bl_label = "fallback 24B jump stub"

    bl_records = bin_to_hex_records(bl_data, 0x08000000)

    is_can = (app_addr == 0x08004000)
    eeprom_addr = 0x0801F800 if is_can else 0x0800F800
    ee_records = bin_to_hex_records(create_default_eeprom_bin(is_can), eeprom_addr)

    with open(app_hex_path, "r") as f:
        app_lines = f.readlines()

    # Insert default EEPROM records right before the EOF record (:00000001FF)
    out_lines = []
    out_lines.extend(bl_records)
    eof_line = None
    for r in app_lines:
        if r.strip().upper() == ":00000001FF":
            eof_line = r
        else:
            out_lines.append(r)
    out_lines.extend(ee_records)
    out_lines.append(eof_line if eof_line else ":00000001FF\n")

    with open(out_hex_path, "w") as f:
        f.writelines(out_lines)

    print(f"Generated standalone merged HEX ({bl_label} + app @ 0x{app_addr:08X} + EEPROM @ 0x{eeprom_addr:08X}): {out_hex_path}")


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: make_standalone.py <app_hex> <out_hex> <app_addr_hex>")
        sys.exit(1)
    merge_hex(sys.argv[1], sys.argv[2], int(sys.argv[3], 16))
