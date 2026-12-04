import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from gw6.module_abi import verify
from gw6.prepare_kernel import default_toolchain_url, source_soc


class Watch6Tests(unittest.TestCase):
    def test_root_level_build_config_and_stock_config_resolve_soc(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / 'build.config.erd5515_common').write_text('TARGET_SOC=s5e5515\n')
            soc, files = source_soc(source, {'CONFIG_SOC_SAMSUNG': 'y', 'CONFIG_SOC_S5E5515': 'y'})
            self.assertEqual(soc, 's5e5515')
            self.assertEqual([path.name for path in files], ['build.config.erd5515_common'])

    def test_soc_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / 'build.config.erd5515_common').write_text('TARGET_SOC=s5e5515\n')
            (source / 'build.config.erd5515_board').write_text('TARGET_SOC=s5e9925\n')
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                source_soc(source, {'CONFIG_SOC_S5E5515': 'y'})

    def test_android_13_watch6_toolchain_uses_kernel_build_branch(self):
        url = default_toolchain_url({'branch': 'android13-5.15', 'clang_version': 'r450784e'})
        self.assertIn('/refs/heads/master-kernel-build-2022/', url)
        self.assertTrue(url.endswith('/clang-r450784e.tar.gz'))

    def test_module_abi_checks_each_stock_crc_and_missing_symbol(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            baseline = root / 'baseline.json'
            baseline.write_text(json.dumps({
                'module_count': 1,
                'kernel_release': '5.15.180-test',
                'vendor_boot': {'vendor_boot_sha256': '0' * 64},
                'modules': [{
                    'name': 'lib/modules/example.ko',
                    'vermagic': '5.15.180-test SMP preempt mod_unload modversions aarch64',
                    'crc_entries': {'known': '1234abcd', 'missing': '9999eeee'},
                    'exports': ['critical_export'],
                    'signed': False,
                }],
            }))
            symvers = root / 'Module.symvers'
            symvers.write_text('0x1234abcd known vmlinux EXPORT_SYMBOL\n')
            protection = root / 'module-protection.json'
            protection.write_text(json.dumps({
                'module_sig_protect': 'y',
                'symbols': {'gki_module_protected_exports.h': ['critical_export']},
            }))
            report_path = root / 'report.json'
            with self.assertRaisesRegex(ValueError, 'failed'):
                verify(baseline, symvers, '5.15.180-test', protection, report_path)
            report = json.loads(report_path.read_text())
            row = report['modules'][0]
            self.assertEqual(row['unresolved_symbols'], ['missing'])
            self.assertEqual(row['protected_exports'], ['critical_export'])
            self.assertEqual(report['checked_module_count'], 1)
            self.assertEqual(report['unchecked_module_count'], 0)
            self.assertEqual(report['baseline_kernel_release'], '5.15.180-test')


if __name__ == '__main__':
    unittest.main()
