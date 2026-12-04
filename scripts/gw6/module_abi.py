#!/usr/bin/env python3
"""Extract and verify the Galaxy Watch 6 vendor-ramdisk module ABI."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from elftools.elf.elffile import ELFFile

from common import sha256, write_json


def legacy_lz4(data: bytes) -> bytes:
    import lz4.block

    if data[:4] != b'\x02\x21\x4c\x18':
        raise ValueError('Not an Android legacy LZ4 stream')
    output, offset = bytearray(), 4
    while offset + 4 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], 'little')
        offset += 4
        if not size or offset + size > len(data):
            break
        output.extend(lz4.block.decompress(data[offset:offset + size], uncompressed_size=8 * 1024 * 1024))
        offset += size
    if not output:
        raise ValueError('vendor_boot ramdisk is not a supported legacy LZ4 stream')
    return bytes(output)


def align(value: int, boundary: int) -> int:
    return (value + boundary - 1) // boundary * boundary


def vendor_ramdisk_fragments(raw: bytes) -> list[dict]:
    page = int.from_bytes(raw[12:16], 'little')
    size = int.from_bytes(raw[24:28], 'little')
    version = int.from_bytes(raw[8:12], 'little')
    if version < 4:
        return [{'name': 'vendor_ramdisk', 'size': size, 'offset': 0}]
    if len(raw) < 2128:
        raise ValueError('Truncated vendor_boot v4 header')
    dtb_size = int.from_bytes(raw[2100:2104], 'little')
    table_size = int.from_bytes(raw[2112:2116], 'little')
    count = int.from_bytes(raw[2116:2120], 'little')
    entry_size = int.from_bytes(raw[2120:2124], 'little')
    table_offset = align(align(page + size, page) + dtb_size, page)
    if entry_size < 44 or count * entry_size != table_size or table_offset + table_size > len(raw):
        raise ValueError('Invalid vendor_boot v4 ramdisk table')
    rows = []
    for index in range(count):
        start = table_offset + index * entry_size
        fragment_size = int.from_bytes(raw[start:start + 4], 'little')
        fragment_offset = int.from_bytes(raw[start + 4:start + 8], 'little')
        name = raw[start + 12:start + 44].split(b'\0', 1)[0].decode('ascii', 'replace')
        if fragment_offset + fragment_size > size:
            raise ValueError(f'Ramdisk table entry {index} extends beyond vendor ramdisk')
        rows.append({'name': name or f'fragment-{index}', 'size': fragment_size, 'offset': fragment_offset})
    return rows


def vendor_ramdisk(vendor_boot: Path) -> tuple[bytes, dict]:
    raw = vendor_boot.read_bytes()
    if raw[:8] != b'VNDRBOOT':
        raise ValueError('Not an Android vendor_boot image')
    page = int.from_bytes(raw[12:16], 'little')
    size = int.from_bytes(raw[24:28], 'little')
    if page < 2112 or page + size > len(raw):
        raise ValueError('Invalid vendor_boot ramdisk bounds')
    fragments = vendor_ramdisk_fragments(raw)
    output, compression_types = bytearray(), set()
    for fragment in fragments:
        compressed = raw[page + fragment['offset']:page + fragment['offset'] + fragment['size']]
        if compressed[:4] == b'\x04\x22\x4d\x18':
            import lz4.frame
            output.extend(lz4.frame.decompress(compressed))
            compression_types.add('lz4-frame')
        elif compressed[:4] == b'\x02\x21\x4c\x18':
            output.extend(legacy_lz4(compressed))
            compression_types.add('lz4-legacy')
        else:
            output.extend(compressed)
            compression_types.add('uncompressed')
    return bytes(output), {'header_magic': 'VNDRBOOT', 'header_version': int.from_bytes(raw[8:12], 'little'),
                           'page_size': page, 'ramdisk_size': size, 'fragments': fragments,
                           'compression': sorted(compression_types),
                           'vendor_boot_sha256': sha256(vendor_boot)}


def cpio_modules(data: bytes) -> tuple[dict[str, bytes], int, int]:
    modules, position, trailers, entries = {}, 0, 0, 0
    while position < len(data):
        while position < len(data) and data[position] == 0:
            position += 1
        if position >= len(data):
            break
        header = data[position:position + 110]
        if len(header) != 110 or header[:6] not in (b'070701', b'070702'):
            raise ValueError(f'Invalid CPIO header at {position}')
        size = int(header[54:62], 16)
        namesize = int(header[94:102], 16)
        end_name = position + 110 + namesize
        if namesize < 1 or end_name > len(data) or data[end_name - 1:end_name] != b'\0':
            raise ValueError('Invalid CPIO filename')
        name = data[position + 110:end_name - 1].decode('utf-8', 'strict')
        start = (end_name + 3) & ~3
        if start + size > len(data):
            raise ValueError(f'Truncated CPIO member: {name}')
        entries += 1
        if name == 'TRAILER!!!':
            trailers += 1
        elif name.endswith('.ko'):
            if name in modules:
                raise ValueError(f'Duplicate CPIO module: {name}')
            modules[name] = data[start:start + size]
        position = (start + size + 3) & ~3
    return modules, trailers, entries


def module_info(data: bytes) -> dict:
    from io import BytesIO

    module_data = data
    with ELFFile(BytesIO(data)) as elf:
        if elf.elfclass != 64 or elf['e_machine'] != 'EM_AARCH64':
            raise ValueError('Vendor module is not an AArch64 ELF')
        modinfo = elf.get_section_by_name('.modinfo')
        fields = {}
        if modinfo:
            for item in modinfo.data().split(b'\0'):
                if b'=' in item:
                    key, value = item.split(b'=', 1)
                    fields[key.decode('ascii', 'replace')] = value.decode('utf-8', 'replace')
        versions = elf.get_section_by_name('__versions')
        crc_entries = {}
        if versions:
            version_data = versions.data()
            if len(version_data) % 64:
                raise ValueError('Invalid __versions section length')
            for offset in range(0, len(version_data), 64):
                crc = int.from_bytes(version_data[offset:offset + 8], 'little')
                symbol = version_data[offset + 8:offset + 64].split(b'\0', 1)[0].decode('ascii', 'replace')
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', symbol):
                    raise ValueError(f'Invalid module symbol name: {symbol!r}')
                crc_entries[symbol] = f'{crc:08x}'
        symtab = elf.get_section_by_name('.symtab')
        exports = sorted({symbol.name[len('__ksymtab_'):] for symbol in symtab.iter_symbols()
                          if symbol.name.startswith('__ksymtab_') and symbol['st_shndx'] != 'SHN_UNDEF'}) if symtab else []
        signature = module_data.endswith(b'~Module signature appended~\n')
        return {'vermagic': fields.get('vermagic', ''), 'crc_entries': crc_entries,
                'crc_entry_count': len(crc_entries), 'exports': exports, 'signed': signature,
                'sha256': hashlib.sha256(module_data).hexdigest()}


def make_baseline(vendor_boot: Path, output: Path) -> dict:
    cpio, image = vendor_ramdisk(vendor_boot)
    modules, trailers, entries = cpio_modules(cpio)
    rows = []
    for name, data in sorted(modules.items()):
        info = module_info(data)
        rows.append({'name': name, **info})
    result = {'device_family': 'galaxy-watch6', 'source': 'vendor_boot vendor ramdisk',
              'vendor_boot': image, 'ramdisk_entries': entries, 'cpio_trailers': trailers,
              'module_count': len(rows), 'signed_module_count': sum(row['signed'] for row in rows),
              'kernel_release': rows[0]['vermagic'].split(' ', 1)[0] if rows else '',
              'modules': rows,
              'scope': '176 modules extracted from the audited SM-R940 vendor_boot ramdisk; '
                       'vendor_dlkm/system_dlkm and live module loading are outside this baseline.'}
    if result['module_count'] != 176:
        raise ValueError(f'Expected 176 audited vendor-ramdisk modules, found {result["module_count"]}')
    write_json(output, result)
    return result


def verify(baseline_path: Path, symvers_path: Path, release: str, module_protection_path: Path,
           report_path: Path) -> dict:
    baseline = json.loads(baseline_path.read_text())
    symvers = {}
    for line in symvers_path.read_text().splitlines():
        fields = line.split()
        if len(fields) >= 2 and re.fullmatch(r'(?:0x)?[0-9a-fA-F]+', fields[0]):
            symvers[fields[1]] = f'{int(fields[0], 16):08x}'
    if not symvers:
        raise ValueError('Built Module.symvers is empty')
    protection = json.loads(module_protection_path.read_text())
    protected = set(protection.get('symbols', {}).get('gki_module_protected_exports.h', []))
    if protection.get('module_sig_protect') == 'y' and not protected:
        raise ValueError('Built module protection report has no protected exports')
    rows, errors = [], []
    for expected in baseline['modules']:
        name = expected['name']
        expected_crc = expected['crc_entries']
        crc_mismatches = {symbol: {'stock': crc, 'built': symvers.get(symbol)}
                          for symbol, crc in expected_crc.items() if symvers.get(symbol) != crc}
        missing_symbols = sorted(symbol for symbol in expected_crc if symbol not in symvers)
        protected_exports = sorted(set(expected.get('exports', [])) & protected)
        reasons = []
        vermagic = expected['vermagic']
        if not vermagic.startswith(release + ' '):
            reasons.append(f'stock vermagic release differs from rebuilt kernel: {vermagic!r}')
        if crc_mismatches or missing_symbols:
            reasons.append('symbol CRC mismatch or unresolved symbol')
        if protected_exports and not expected['signed']:
            reasons.append('unsigned original module exports signature-protected symbols')
        if reasons:
            errors.append({'module': name, 'reasons': reasons})
        rows.append({'module': name, 'stock_vermagic': vermagic,
                     'stock_crc_entries': len(expected_crc), 'crc_mismatches': crc_mismatches,
                     'unresolved_symbols': missing_symbols, 'stock_signed': expected['signed'],
                     'protected_exports': protected_exports})
    if baseline.get('kernel_release') != release:
        errors.append({'baseline': 'kernel_release', 'reasons': [
            f'ABI baseline is for {baseline.get("kernel_release")!r}, not {release!r}']})
    result = {'device_family': 'galaxy-watch6', 'kernel_release': release,
              'baseline_kernel_release': baseline.get('kernel_release'),
              'baseline_vendor_boot_sha256': baseline['vendor_boot']['vendor_boot_sha256'],
              'baseline_module_count': baseline['module_count'], 'checked_module_count': len(rows),
              'unchecked_module_count': 0,
              'stock_signed_modules': sum(row['stock_signed'] for row in rows),
              'modules_exporting_protected_symbols': sum(bool(row['protected_exports']) for row in rows),
              'crc_mismatches': sum(len(row['crc_mismatches']) for row in rows),
              'unresolved_symbols': sum(len(row['unresolved_symbols']) for row in rows),
              'vermagic_mismatches': sum(not row['stock_vermagic'].startswith(release + ' ') for row in rows),
              'passed': not errors, 'modules': rows, 'errors': errors,
              'scope': 'Static comparison of all 176 audited vendor-ramdisk modules against the rebuilt modules and Module.symvers. '
                       'It does not prove live loading, Samsung AVB acceptance, or device boot.'}
    write_json(report_path, result)
    if errors:
        raise ValueError(f'GW6 module ABI verification failed for {len(errors)} module(s)')
    print(f'GW6 module ABI verified: {len(rows)} vendor-ramdisk modules', flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    baseline = sub.add_parser('baseline')
    baseline.add_argument('--vendor-boot', type=Path, required=True)
    baseline.add_argument('--output', type=Path, required=True)
    verify_parser = sub.add_parser('verify')
    verify_parser.add_argument('--baseline', type=Path, required=True)
    verify_parser.add_argument('--symvers', type=Path, required=True)
    verify_parser.add_argument('--release', required=True)
    verify_parser.add_argument('--module-protection', type=Path, required=True)
    verify_parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'baseline':
        make_baseline(args.vendor_boot, args.output)
    else:
        verify(args.baseline, args.symvers, args.release, args.module_protection, args.report)


if __name__ == '__main__':
    main()
