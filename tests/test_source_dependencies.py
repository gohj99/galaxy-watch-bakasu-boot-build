"""Offline dependency regressions; ZIP contents are text plus inert test bytes."""
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from archive_index import file_identity
from find_source_links import main, resolve, summary


ROOT = 'samsung-opensource-901'
BASE_ITEM = 'samsung-opensource-801'
MODEL = 'SM-T120'
TARGET = 'T120XXS9DQA2'
BASE_VERSION = 'T110XXU8DPA1'
BASE_NAME = 'SM-T110_NA_Opensource.zip'
DEVICE_NAME = 'SM-T120_NA_Opensource_T120XXU8DPA1_diff.zip'
UPDATE_NAME = 'SM-T110_Opensource_' + TARGET + '.zip'


def readme(required, provided):
    return {'README_Kernel.txt': f'1. Download and unzip the kernel source of {required}.\n'
            f'2. Unzip and update the kernel source of {provided}.\n'}


class CatalogClient:
    def __init__(self):
        self.catalogs, self.payloads, self.downloads, self.metadata_calls = {}, {}, [], []
        self.metadata_failures, self.download_failures = set(), set()

    def add_file(self, item, entry):
        self.catalogs.setdefault(item, {'metadata': {'identifier': item}, 'files': []})['files'].append(entry)

    def base(self, item=BASE_ITEM, name=BASE_NAME, sha1='1' * 40):
        self.add_file(item, {'name': name, 'size': 100000000, 'sha1': sha1, 'source': 'original'})

    def overlay(self, item, name, texts, payload='kernel.tar.gz'):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path, text in texts.items():
                archive.writestr(path, text)
            archive.writestr(payload, b'inert test payload; never extracted')
        data = buffer.getvalue()
        self.payloads[item, name] = data
        self.add_file(item, {'name': name, 'size': len(data), 'source': 'original',
                            **{key: hashlib.new(key, data).hexdigest() for key in ('sha1', 'md5', 'sha256')}})

    def metadata(self, item):
        self.metadata_calls.append(item)
        if item in self.metadata_failures:
            raise RuntimeError('HTTP 503 test metadata unavailable')
        if item not in self.catalogs:
            raise RuntimeError('HTTP 404 test archive unavailable')
        return copy.deepcopy(self.catalogs[item])

    def read(self, url, limit=None):
        parts = urlsplit(url).path.strip('/').split('/')
        if len(parts) == 3 and parts[0] == 'download':
            key = parts[1], unquote(parts[2])
            self.downloads.append(key)
            if key in self.download_failures:
                raise RuntimeError('HTTP 503 test download unavailable')
            return self.payloads[key]
        raise RuntimeError('HTTP 403 test Samsung unavailable')

    def archive_items(self):
        return list(self.catalogs)

    def archive_files(self, item):
        return self.catalogs[item]['files']

    def index(self, exclude=()):
        items = []
        for item, catalog in self.catalogs.items():
            if item in exclude:
                continue
            models, versions = set(), set()
            for entry in catalog['files']:
                m, v = file_identity(entry['name'])
                models.update(m)
                versions.update(v)
            items.append({'archive_item': item, 'models': sorted(models), 'firmware_versions': sorted(versions),
                          'files': copy.deepcopy(catalog['files'])})
        return {'schema_version': 2, 'generated_at': '2026-12-04T00:00:00+00:00',
                'item_count': len(items), 'items': items}


class DependencyTests(unittest.TestCase):
    def synthetic(self, device=True):
        client = CatalogClient()
        client.base()
        if device:
            client.overlay(BASE_ITEM, DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1'))
        client.overlay(ROOT, UPDATE_NAME, readme(BASE_VERSION, TARGET))
        return client

    def query(self, client, model=MODEL, firmware=TARGET, explicit='', index=None):
        index = index if index is not None else client.index()
        matches = [e['archive_item'] for e in index['items'] if firmware in e['firmware_versions']]
        report = {'model': model, 'firmware': firmware}
        with patch('find_source_links.read_index', return_value=index), \
                patch('find_source_links.cached_archive_items', return_value=(matches, index)), \
                patch('find_source_links.archive_hint_items', return_value=[]):
            result = resolve(client, model, firmware, explicit, report)
        return result, report

    def test_real_gw6_readmes_resolve_three_packages_across_archives(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/gw6-source-discovery.json').read_text(encoding='utf-8'))
        client = CatalogClient()
        for package in fixture['packages']:
            if not package['readmes']:
                client.base(package['archive_item'], package['file'], package['sha1'])
            else:
                client.overlay(package['archive_item'], package['file'], package['readmes'],
                               payload='R930XXS2CZE1_kernel.tar.gz')
        result, report = self.query(client, 'SM-R940', 'R940XXS2CZF5')
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['name'] for p in result['packages']], [p['file'] for p in fixture['packages']])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'device', 'update'])
        self.assertEqual(result['archive_items'], ['samsung-opensource-13545', 'samsung-opensource-14113'])
        self.assertEqual(client.metadata_calls, ['samsung-opensource-13545'])
        self.assertEqual(len(client.downloads), 2)  # no full source download, no repeated ZIP reads
        update = result['packages'][-1]
        self.assertIn('R940XXS2CZF5', update['dependency_evidence']['provided_versions'])
        self.assertIn('R940XXS2CZE1', update['dependency_evidence']['provided_versions'])
        self.assertIn('R930XXS2CZE1_kernel.tar.gz', update['dependency_evidence']['kernel_members'])
        self.assertTrue(update['dependency_evidence']['checksums_verified']['sha1'])
        self.assertTrue(result['packages'][0]['selection_evidence'][0]['readmes'])
        self.assertIn('samsung-opensource-13545', summary(report | {'status': 'success', 'result': result}))

    def test_non_gw6_versions_follow_readmes_and_ignore_unrelated_packages(self):
        client = self.synthetic()
        client.overlay(BASE_ITEM, DEVICE_NAME.replace('T120', 'T130'), readme(BASE_VERSION, 'T130XXU8DPA1'))
        client.overlay(ROOT, UPDATE_NAME.replace(TARGET, 'T120XXS7AAA1'), readme('T110XXU6AAA1', 'T120XXS7AAA1'))
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['name'] for p in result['packages']], [BASE_NAME, DEVICE_NAME, UPDATE_NAME])
        self.assertEqual(len(client.downloads), 2)
        self.assertEqual(result['packages'][0]['metadata_source'], 'live_metadata')

    def test_explicit_target_archive_still_resolves_other_archives(self):
        result, report = self.query(self.synthetic(), explicit='901')
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual(report['discovery']['method'], 'explicit_archive_item')
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'device', 'update'])

    def test_missing_dependency_is_incomplete_and_has_no_source_urls(self):
        client = self.synthetic()
        del client.catalogs[BASE_ITEM]
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertEqual(result['source_urls'], '')
        self.assertIn('missing_dependency', [e['kind'] for e in result['resolution_errors']])
        self.assertEqual(result['missing_roles'], ['base', 'device'])

    def test_model_prefix_alone_cannot_bind_an_old_base(self):
        client = self.synthetic(device=False)
        client.overlay(BASE_ITEM, DEVICE_NAME.replace('DPA1', 'AAA1'), readme('T110XXU6AAA1', 'T120XXU6AAA1'))
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertNotIn('base', [p['role'] for p in result['packages']])

    def test_other_model_patch_cannot_supply_missing_target_patch(self):
        client = self.synthetic(device=False)
        client.overlay(BASE_ITEM, DEVICE_NAME.replace('T120', 'T130'), readme(BASE_VERSION, 'T130XXU8DPA1'))
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertEqual(result['missing_roles'], ['device'])
        self.assertNotIn('device', [p['role'] for p in result['packages']])

    def test_other_region_patch_is_not_selected(self):
        client = self.synthetic(device=False)
        client.overlay(BASE_ITEM, DEVICE_NAME.replace('XX', 'ZC'), readme(BASE_VERSION, 'T120ZCU8DPA1'))
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertIn('device', result['missing_roles'])

    def test_ambiguous_bases_are_reported_with_candidates(self):
        client = self.synthetic()
        client.base('samsung-opensource-802', sha1='2' * 40)
        client.overlay('samsung-opensource-802', DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1'))
        result, _ = self.query(client)
        errors = [e for e in result['resolution_errors'] if e['kind'] == 'ambiguous_dependency']
        self.assertFalse(result['complete'])
        self.assertEqual(len(errors[0]['candidates']), 2)

    def test_identical_base_mirrors_are_deduplicated_by_checksum_and_size(self):
        client = self.synthetic()
        client.base('samsung-opensource-802')
        client.overlay('samsung-opensource-802', DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1'))
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual(len(result['packages'][0]['equivalent_urls']), 1)

    def test_cycles_are_reported_without_infinite_recursion(self):
        client = CatalogClient()
        client.overlay(ROOT, UPDATE_NAME, readme(BASE_VERSION, TARGET))
        client.overlay(BASE_ITEM, 'SM-T110_Opensource_' + BASE_VERSION + '.zip', readme(TARGET, BASE_VERSION))
        result, _ = self.query(client)
        cycles = [e for e in result['resolution_errors'] if e['kind'] == 'cycle']
        self.assertFalse(result['complete'])
        self.assertEqual(cycles[0]['path'], [TARGET, BASE_VERSION, TARGET])

    def test_recursive_firmware_updates_keep_topological_order(self):
        client = self.synthetic()
        intermediate = 'T110XXU8DPB2'
        client.catalogs[ROOT]['files'].clear()
        client.overlay(ROOT, UPDATE_NAME, readme(intermediate, TARGET))
        name = 'SM-T110_Opensource_' + intermediate + '.zip'
        client.overlay('samsung-opensource-850', name, readme(BASE_VERSION, intermediate))
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['name'] for p in result['packages']], [BASE_NAME, DEVICE_NAME, name, UPDATE_NAME])

    def third_archive(self):
        client = self.synthetic(device=False)
        # A different variant README identifies the shared base; only its
        # evidence may be used, never that variant's patch.
        client.overlay(BASE_ITEM, DEVICE_NAME.replace('T120', 'T130'), readme(BASE_VERSION, 'T130XXU8DPA1'))
        client.overlay('samsung-opensource-803', DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1'))
        return client

    def test_model_patch_can_be_in_a_third_archive(self):
        client = self.third_archive()
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['archive_item'] for p in result['packages']], [BASE_ITEM, 'samsung-opensource-803', ROOT])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'device', 'update'])

    def test_model_patch_archive_scan_fallback(self):
        client = self.third_archive()
        result, _ = self.query(client, index=client.index(exclude=['samsung-opensource-803']))
        self.assertTrue(result['complete'], result['resolution_errors'])
        scan = next(d['archive_scan'] for d in result['dependency_discovery'] if d['method'] == 'model_overlay_index')
        self.assertTrue(scan['complete'])

    def test_model_patch_ambiguity_is_not_merged(self):
        client = self.third_archive()
        client.overlay('samsung-opensource-804', DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1') | {'README.txt': 'different patch'})
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        errors = [e for e in result['resolution_errors'] if e['kind'] == 'ambiguous_dependency']
        self.assertEqual(len(errors[0]['candidates']), 2)

    def test_cross_archive_corrupt_download_is_not_accepted(self):
        client = self.synthetic()
        client.payloads[BASE_ITEM, DEVICE_NAME] += b'corrupted'
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertEqual(result['source_urls'], '')
        self.assertTrue(any('size' in e['detail'] for e in result['resolution_errors']))

    def test_large_overlay_without_readme_cannot_be_complete(self):
        client = self.synthetic()
        client.catalogs[ROOT]['files'][0]['size'] = 17 << 20
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertIn('missing_readme_dependency', [e['kind'] for e in result['resolution_errors']])

    def test_readme_shared_build_can_match_when_external_filename_omits_it(self):
        client = self.synthetic()
        client.catalogs[ROOT]['files'].clear()
        texts = readme(BASE_VERSION, 'T110XXS8DPZ1')
        texts['README.txt'] = ('The Kernel Source Codes in the version below are all the same.\n'
                               'T110XXS8DPZ1\n' + TARGET + '\n')
        client.overlay(ROOT, UPDATE_NAME.replace(TARGET, 'T110XXS8DPZ1'), texts)
        result, _ = self.query(client, explicit='901')
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertIn(TARGET, result['packages'][-1]['dependency_evidence']['provided_versions'])

    def test_base_build_with_model_diff_needs_no_firmware_update(self):
        client = self.synthetic()
        result, _ = self.query(client, firmware='T120XXU8DPA1')
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'device'])
        self.assertEqual(result['missing_roles'], [])

    def test_official_base_build_without_any_overlay_is_complete(self):
        client = CatalogClient()
        client.base(ROOT, 'SM-T120_Opensource.zip')
        row = {'upload_id': '901', 'models': [MODEL], 'versions': [TARGET],
               'filenames': ['SM-T120_Opensource.zip'], 'search_url': 'https://opensource.samsung.com/uploadSearch?test'}
        with patch('find_source_links.discover_rows', return_value=([row], [])):
            result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['role'] for p in result['packages']], ['base'])

    def test_official_row_does_not_hide_a_missing_update_for_a_model_diff(self):
        client = self.synthetic()
        del client.catalogs[ROOT]
        row = {'upload_id': '801', 'models': ['SM-T110', MODEL], 'versions': [TARGET, BASE_VERSION],
               'filenames': [BASE_NAME, DEVICE_NAME], 'search_url': 'https://opensource.samsung.com/uploadSearch?test'}
        with patch('find_source_links.discover_rows', return_value=([row], [])):
            result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertIn('update', result['missing_roles'])
        self.assertIn('missing_firmware_provider', [e['kind'] for e in result['resolution_errors']])

    def test_unreadable_matching_candidate_blocks_complete_result(self):
        client = self.synthetic()
        client.base('samsung-opensource-802', sha1='2' * 40)
        client.overlay('samsung-opensource-802', DEVICE_NAME, readme(BASE_VERSION, 'T120XXU8DPA1'))
        client.download_failures.add(('samsung-opensource-802', DEVICE_NAME))
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertIn('unreadable_dependency_candidate', [e['kind'] for e in result['resolution_errors']])

    def test_live_metadata_failure_retains_index_fallback_and_provenance(self):
        client = self.synthetic()
        client.metadata_failures.add(BASE_ITEM)
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual(result['packages'][0]['metadata_source'], 'repository_index_fallback')
        self.assertTrue(result['dependency_warnings'])

    def test_stale_target_index_refreshes_before_declaring_dependencies_missing(self):
        client = self.synthetic()
        index = client.index(exclude=[BASE_ITEM])
        client.catalogs[ROOT]['files'].extend(client.catalogs.pop(BASE_ITEM)['files'])
        for (item, name), payload in list(client.payloads.items()):
            if item == BASE_ITEM:
                client.payloads[ROOT, name] = payload
        result, _ = self.query(client, index=index)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'device', 'update'])
        self.assertEqual(client.metadata_calls, [ROOT])

    def test_same_model_full_base_requires_no_device_overlay(self):
        client = CatalogClient()
        client.base()
        client.overlay(ROOT, 'SM-T110_Opensource_T110XXS9DQA2.zip', readme(BASE_VERSION, 'T110XXS9DQA2'))
        # Same-archive README explicitly binds the generic base version.
        client.catalogs[ROOT]['files'].extend(client.catalogs.pop(BASE_ITEM)['files'])
        result, _ = self.query(client, model='SM-T110', firmware='T110XXS9DQA2')
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'update'])
        self.assertEqual(result['missing_roles'], [])

    def test_same_model_diff_is_a_firmware_update(self):
        client = CatalogClient()
        client.base(ROOT, 'SM-T120_Opensource.zip')
        client.overlay(ROOT, 'SM-T120_Opensource_' + TARGET + '_diff.zip', readme('T120XXU8DPA1', TARGET))
        result, _ = self.query(client)
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertEqual([p['role'] for p in result['packages']], ['base', 'update'])

    def test_samsung_finds_dependency_missing_from_repository_index(self):
        client = self.synthetic()
        row = {'upload_id': '801', 'models': ['SM-T110', MODEL], 'versions': [BASE_VERSION],
               'filenames': [BASE_NAME, DEVICE_NAME], 'search_url': 'https://opensource.samsung.com/uploadSearch?test'}
        with patch('find_source_links.discover_rows', return_value=([row], [])):
            result, _ = self.query(client, index=client.index(exclude=[BASE_ITEM]))
        self.assertTrue(result['complete'], result['resolution_errors'])
        self.assertTrue(any(d['method'] == 'samsung_and_archive_fallback' for d in result['dependency_discovery']))

    def test_archive_scan_finds_generic_base_without_exact_version_filename(self):
        client = self.synthetic()
        result, _ = self.query(client, index=client.index(exclude=[BASE_ITEM]))
        self.assertTrue(result['complete'], result['resolution_errors'])
        scan = next(d['archive_scan'] for d in result['dependency_discovery'] if 'archive_scan' in d)
        self.assertTrue(scan['complete'])

    def test_multiple_readme_base_versions_are_not_claimed_complete(self):
        client = self.synthetic()
        client.catalogs[ROOT]['files'].clear()
        texts = readme(BASE_VERSION, TARGET)
        texts['other_kernel.txt'] = 'Download and unzip the kernel source of T110XXU7AAA1.'
        client.overlay(ROOT, UPDATE_NAME, texts)
        result, _ = self.query(client)
        self.assertFalse(result['complete'])
        self.assertIn('ambiguous_readme_dependency', [e['kind'] for e in result['resolution_errors']])

    def test_cli_outputs_complete_and_incomplete_results_consistently(self):
        for complete in (True, False):
            with self.subTest(complete=complete), tempfile.TemporaryDirectory() as directory:
                client = self.synthetic()
                if not complete:
                    del client.catalogs[BASE_ITEM]
                index = client.index()
                out, actions, step = Path(directory) / 'out', Path(directory) / 'outputs', Path(directory) / 'step'
                out.mkdir()
                (out / 'source-urls.txt').write_text('stale previous result', encoding='utf-8')
                argv = ['find_source_links.py', '--model', MODEL, '--firmware', TARGET, '--output', str(out)]
                with patch.object(sys, 'argv', argv), patch('find_source_links.Client', return_value=client), \
                        patch('find_source_links.read_index', return_value=index), \
                        patch('find_source_links.archive_hint_items', return_value=[]), \
                        patch.dict(os.environ, {'GITHUB_OUTPUT': str(actions), 'GITHUB_STEP_SUMMARY': str(step)}):
                    self.assertEqual(main(), 0 if complete else 2)
                report = json.loads((out / 'source-links.json').read_text(encoding='utf-8'))
                self.assertEqual(report['status'], 'success' if complete else 'incomplete')
                rendered = (out / 'summary.md').read_text(encoding='utf-8')
                outputs = dict(line.split('=', 1) for line in actions.read_text(encoding='utf-8').splitlines())
                self.assertEqual(outputs['complete'], str(complete).lower())
                self.assertEqual(outputs['source_urls'], report['result']['source_urls'])
                self.assertEqual(step.read_text(encoding='utf-8'), rendered)
                self.assertEqual((out / 'source-urls.txt').exists(), complete)
                if complete:
                    self.assertEqual((out / 'source-urls.txt').read_text(encoding='utf-8').strip(), outputs['source_urls'])
                else:
                    self.assertIn('Dependency resolution incomplete', rendered)
                    self.assertNotIn('Build input: `source_urls`', rendered)


if __name__ == '__main__':
    unittest.main()
