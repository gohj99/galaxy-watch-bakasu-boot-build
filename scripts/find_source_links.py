#!/usr/bin/env python3
"""Resolve a Samsung model/build to ordered Internet Archive source URLs.

Samsung's public search table supplies upload IDs and supported builds. If it is
unavailable, known archive hints and the Archive collection's file index provide
discovery. Live metadata supplies filenames; small overlay ZIP READMEs supply
base-source dependencies. No source files or archive instructions are executed.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

from common import write_json
from archive_index import INDEX_PATH, file_identity, read_index, models_from_firmware


SAMSUNG_SEARCH = 'https://opensource.samsung.com/uploadSearch'
ARCHIVE = 'https://archive.org'
MAX_OVERLAY_SIZE = 16 << 20
MODEL_RE = re.compile(r'SM-[A-Z0-9]{3,16}')
ARCHIVE_HINTS = Path(__file__).resolve().parents[1] / 'data/archive-source-hints.json'
ARCHIVE_SCAN_SECONDS = 600
ARCHIVE_SCAN_WORKERS = 16
ARCHIVE_ITEM_PAGE_SIZE = 1000


def firmware_in_name(firmware: str, name: str) -> bool:
    return firmware in re.split(r'[^A-Z0-9]+', name.upper())


def validate_inputs(model: str, firmware: str) -> tuple[str, str]:
    model, firmware = model.strip().upper(), firmware.strip().upper()
    if not MODEL_RE.fullmatch(model):
        raise ValueError('Invalid model format; expected a value such as SM-L315F.')
    if not re.fullmatch(r'[A-Z0-9]{8,40}', firmware) or not firmware.startswith(model[3:]):
        raise ValueError('Firmware must be the full build identifier for this model, such as L315FXXS3BZF4.')
    return model, firmware


def normalize_item(value: str) -> str:
    value = value.strip()
    if value.startswith('https://'):
        parsed = urllib.parse.urlsplit(value)
        parts = parsed.path.strip('/').split('/')
        if (parsed.netloc != 'archive.org' or len(parts) < 2
                or parts[0] not in ('details', 'download', 'metadata')):
            raise ValueError('archive_item must be a Samsung Open Source Archive.org item ID or details URL.')
        value = parts[1]
    if value.isdigit():
        value = 'samsung-opensource-' + value
    if not re.fullmatch(r'samsung-opensource-\d+', value):
        raise ValueError('Invalid archive_item; expected samsung-opensource-14120 or 14120.')
    return value


class SamsungSearchParser(HTMLParser):
    """Read desktop table rows; ignore the duplicate mobile download rows."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.cells = None
        self.cell = None
        self.upload_id = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'tr':
            self.cells, self.cell, self.upload_id = {}, None, None
        elif tag == 'td' and self.cells is not None:
            classes = attrs.get('class', '').split()
            self.cell = next((c for c in classes if c in ('col-model', 'col-version', 'col-desc')), None)
            if self.cell:
                self.cells[self.cell] = [attrs.get('title', '')]
        elif tag == 'br' and self.cell:
            self.cells[self.cell].append('\n')
        elif tag == 'a' and self.cells is not None:
            match = re.search(r'''showSrcDownPop\(['"](\d+)['"]''', attrs.get('href', ''))
            if match:
                self.upload_id = match.group(1)

    def handle_data(self, data):
        if self.cell:
            self.cells[self.cell].append(data)

    def handle_endtag(self, tag):
        if tag == 'td':
            self.cell = None
        elif tag == 'tr' and self.cells is not None:
            if self.upload_id and 'col-model' in self.cells:
                self.rows.append({
                    'upload_id': self.upload_id,
                    'models': sorted(set(re.findall(r'\bSM-[A-Z0-9]+\b', ''.join(self.cells['col-model']).upper()))),
                    'versions': sorted(set(re.findall(r'\b[A-Z0-9]{8,40}\b', ''.join(self.cells.get('col-version', [])).upper()))),
                    'filenames': sorted(set(re.findall(r'[A-Za-z0-9_.+-]+\.zip', ''.join(self.cells.get('col-desc', [])), re.I))),
                })
            self.cells, self.cell = None, None


class Client:
    def read(self, url: str, limit: int = 8 << 20) -> bytes:
        for attempt in range(3):
            try:
                request = urllib.request.Request(url, headers={
                    'User-Agent': 'galaxy-watch-bakasu-boot-build source-link-resolver',
                })
                with urllib.request.urlopen(request, timeout=45) as response:
                    data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError(f'Response exceeds {limit} bytes; parsing stopped: {url}')
                return data
            except (OSError, urllib.error.URLError) as error:
                if (isinstance(error, urllib.error.HTTPError)
                        and error.code != 429 and not 500 <= error.code <= 599):
                    raise RuntimeError(f'HTTP {error.code} while requesting {url}') from error
                if attempt == 2:
                    raise RuntimeError(f'Request failed after three attempts: {url} ({error})') from error
                time.sleep(2 * (attempt + 1))
        raise AssertionError('unreachable')

    def metadata(self, item: str) -> dict:
        data = json.loads(self.read(f'{ARCHIVE}/metadata/{item}'))
        if data.get('metadata', {}).get('identifier') != item or not data.get('files'):
            raise ValueError(f'Archive.org item is missing or contains no files: {item}')
        return data

    def archive_items(self) -> list[str]:
        """Page through all collection item metadata identifiers."""
        page_size, page, total, fetched, identifiers = ARCHIVE_ITEM_PAGE_SIZE, 1, None, 0, []
        while total is None or fetched < total:
            url = ARCHIVE + '/advancedsearch.php?' + urllib.parse.urlencode({
                'q': 'collection:samsung-opensource', 'fl[]': 'identifier',
                'rows': page_size, 'page': page, 'output': 'json', 'sort[]': 'identifier asc',
            })
            data = json.loads(self.read(url))
            response = data.get('response', {})
            docs = response.get('docs', [])
            found = response.get('numFound')
            if not isinstance(found, int) or not isinstance(docs, list):
                raise ValueError('Invalid Archive.org item list response.')
            if total is None:
                total = found
            elif found != total:
                raise ValueError('The Archive.org item list changed during pagination; firmware coverage is unverified.')
            expected = min(page_size, total - fetched)
            if len(docs) != expected:
                raise ValueError('The Archive.org item list is incomplete; firmware coverage is unverified.')
            fetched += len(docs)
            for doc in docs:
                identifier = doc.get('identifier') if isinstance(doc, dict) else None
                if identifier == 'samsung-opensource-':
                    continue
                if not isinstance(identifier, str) or not re.fullmatch(r'samsung-opensource-\d+', identifier):
                    raise ValueError('Archive.org returned an invalid Samsung source archive ID.')
                identifiers.append(identifier)
            page += 1
        if len(set(identifiers)) != len(identifiers):
            raise ValueError('The Archive.org item list contains duplicate archive IDs.')
        return sorted(identifiers, key=lambda item: int(item.rsplit('-', 1)[-1]), reverse=True)

    def archive_files(self, item: str) -> list[dict]:
        data = json.loads(self.read(f'{ARCHIVE}/metadata/{item}/files'))
        if not isinstance(data.get('result'), list):
            raise ValueError('Archive.org returned no file list for ' + item)
        return data['result']


def discover_rows(client: Client, model: str, firmware: str) -> tuple[list[dict], list[str]]:
    errors = []
    # Firmware search also finds builds listed only inside update filenames.
    for query in dict.fromkeys(q for q in (firmware, model) if q):
        url = SAMSUNG_SEARCH + '?' + urllib.parse.urlencode({'searchValue': query})
        try:
            body = client.read(url).decode('utf-8', 'replace')
            if 'cf-chl-' in body or 'Just a moment' in body:
                raise ValueError('Samsung search returned a Cloudflare verification page.')
            parser = SamsungSearchParser()
            parser.feed(body)
            matches = [row | {'search_url': url} for row in parser.rows
                       if model in row['models'] and (not firmware or firmware in row['versions']
                       or any(firmware_in_name(firmware, name) for name in row['filenames']))]
            if matches:
                return list({row['upload_id']: row for row in matches}.values()), errors
        except (ValueError, RuntimeError) as error:
            errors.append(str(error))
    detail = '; '.join(errors) if errors else 'No Samsung search record matches both the model and full firmware version.'
    raise ValueError(detail)


def archive_hint_items(model: str) -> list[str]:
    """Hints locate known items; live metadata must still match the build."""
    data = json.loads(ARCHIVE_HINTS.read_text(encoding='utf-8'))
    return list(dict.fromkeys(normalize_item(entry['archive_item']) for entry in data['items']
                              if model in entry['models']))


def cached_archive_items(model: str, firmware: str) -> tuple[list[str], dict]:
    """Return cached Archive.org items whose indexed ZIP names match the build."""
    index = read_index(INDEX_PATH)
    matches = []
    for entry in index['items']:
        # Older indexes derived models only from a ZIP's leading SM-... name.
        # Shared source ZIPs can be named SM-R930 while listing an R940 build;
        # the exact firmware prefix is also a reliable model identity here.
        if (firmware in entry['firmware_versions']
                and (model in entry['models'] or firmware.startswith(model[3:]))):
            matches.append(entry['archive_item'])
    return matches, index


def discover_archive_items(client: Client, firmware: str, report: dict,
                           skip: set[str], base_model: str = '', patch_model: str = '') -> list[str]:
    """Scan filename lists when Samsung and the known-item hints cannot help.

    Complete all indexed items before choosing a result. An interrupted scan or
    unreadable item must not hide another possible firmware match.
    """
    items = [item for item in client.archive_items() if item not in skip]
    scan = {'total_items': len(items), 'checked_items': 0, 'complete': False,
            'matches': [], 'error_count': 0, 'errors': []}
    report['archive_scan'] = scan
    started = time.monotonic()

    def inspect(item):
        try:
            files = original_zip_files({'files': client.archive_files(item)})
            return item, any((firmware and firmware_in_name(firmware, f['name'])) or
                             (base_model and is_base(f) and model_in_package(base_model, f['name'])) or
                             (patch_model and is_model_overlay(f, patch_model))
                             for f in files), None
        except (ValueError, RuntimeError, OSError) as error:
            return item, False, str(error)

    print(f'Samsung search is unavailable; checking file lists for {len(items)} Archive.org items.', flush=True)
    with ThreadPoolExecutor(max_workers=ARCHIVE_SCAN_WORKERS) as executor:
        for start in range(0, len(items), ARCHIVE_SCAN_WORKERS):
            if time.monotonic() - started >= ARCHIVE_SCAN_SECONDS:
                break
            batch = items[start:start + ARCHIVE_SCAN_WORKERS]
            for item, matches, error in executor.map(inspect, batch):
                scan['checked_items'] += 1
                if matches:
                    scan['matches'].append(item)
                if error:
                    scan['error_count'] += 1
                    if len(scan['errors']) < 20:
                        scan['errors'].append({'archive_item': item, 'error': error})
            if start % (ARCHIVE_SCAN_WORKERS * 16) == 0:
                print(f"Checked {scan['checked_items']}/{len(items)} Archive.org items.", flush=True)
    scan['complete'] = scan['checked_items'] == len(items) and scan['error_count'] == 0
    if not scan['complete']:
        raise ValueError('Archive.org file index scan is incomplete or has request failures; candidates are unknown. '
                         'Provide a known archive_item to query it directly.')
    if not scan['matches']:
        raise ValueError('No source package exactly matches this full firmware version in the Archive.org file lists. '
                         'The archive may not contain this version yet.')
    return scan['matches']


def model_in_package(model: str, name: str) -> bool:
    # E.g. SM-L315U_L3150_Opensource_dts.zip serves both named models.
    prefix = re.split('_opensource', name, flags=re.I)[0].upper()
    return any(part in (model, model[3:]) for part in prefix.split('_'))


def original_zip_files(metadata: dict) -> list[dict]:
    return [f for f in metadata['files'] if f.get('source') == 'original'
            and f['name'].lower().endswith('.zip')
            and str(f.get('private', '')).lower() not in ('true', '1')]


def file_url(item: str, name: str) -> str:
    return f'{ARCHIVE}/download/{item}/' + urllib.parse.quote(name, safe='')


def is_base(entry: dict) -> bool:
    return bool(re.fullmatch(r'SM-[A-Z0-9]+(?:_[A-Z0-9]+)*_Opensource\.zip', entry['name'], re.I))


def is_model_overlay(entry: dict, model: str, evidence: dict | None = None) -> bool:
    name = entry['name']
    if not model_in_package(model, name):
        return False
    if name.lower().endswith('_dts.zip'):
        return True
    # A model diff adapts another model's base. A same-model firmware diff is
    # an update instead; never select it merely because its filename says diff.
    return bool(name.lower().endswith('_diff.zip') and not any(
        version.startswith(model[3:]) for version in (evidence or {}).get('base_versions', [])))


def package_record(item: str, entry: dict, role: str, evidence: dict | None = None) -> dict:
    return {'role': role, 'archive_item': item, 'archive_url': f'{ARCHIVE}/details/{item}',
            'metadata_url': f'{ARCHIVE}/metadata/{item}', 'name': entry['name'],
            'url': file_url(item, entry['name']), 'bytes': int(entry.get('size', 0)),
            **{key: entry.get(key) for key in ('sha256', 'sha1', 'md5')},
            'dependency_evidence': evidence, 'selection_evidence': []}


def read_dependencies(client: Client, item: str, entry: dict) -> dict:
    """Download only small overlay ZIPs; read text, never extract or execute."""
    size = int(entry.get('size', 0))
    if size > MAX_OVERLAY_SIZE:
        return {'readmes': [], 'base_versions': [], 'provided_versions': [], 'readme_checked': False,
                'note': 'File exceeds 16 MiB; only index metadata and the filename were checked, not the README.'}
    data = client.read(file_url(item, entry['name']), MAX_OVERLAY_SIZE)
    if size and len(data) != size:
        raise ValueError('Downloaded size does not match Archive.org metadata: ' + entry['name'])
    verified = {}
    for algorithm in ('sha256', 'sha1', 'md5'):
        if entry.get(algorithm) and hashlib.new(algorithm, data).hexdigest() != entry[algorithm].lower():
            raise ValueError('Downloaded checksum does not match Archive.org metadata: ' + entry['name'])
        if entry.get(algorithm):
            verified[algorithm] = entry[algorithm].lower()
    readmes, versions, provided = [], set(), set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        kernel_members = [m.filename for m in archive.infolist()
                          if not m.is_dir() and re.search(r'kernel.*\.tar(?:\.gz|\.xz)?$', m.filename, re.I)]
        for member in archive.infolist():
            name = member.filename
            if (member.is_dir() or member.file_size > 256 << 10
                    or 'platform' in name.lower()
                    or not re.search(r'(?:readme[^/]*\.txt|[^/]+_kernel\.txt)$', name, re.I)):
                continue
            if len(readmes) >= 16:
                raise ValueError('Unexpected number of README files: ' + entry['name'])
            text = archive.read(member).decode('utf-8-sig', 'replace')
            refs = re.findall(r'download\s+and\s+unzip\s+the\s+kernel\s+source\s+of\s+([A-Z0-9]{8,40})', text, re.I)
            supplies = re.findall(r'unzip\s+and\s+update\s+the\s+kernel\s+source\s+of\s+([A-Z0-9]{8,40})', text, re.I)
            # Samsung reuses a payload (and its internal filename) across full
            # builds. Only an explicit kernel equivalence statement is evidence.
            equivalent = bool(re.search(r'kernel[^.\n]{0,200}\bsame\b', text, re.I))
            aliases = re.findall(r'^\s*([A-Z][A-Z0-9]{7,39})\s*$', text, re.M) if equivalent else []
            supplies = sorted(set(v.upper() for v in supplies + aliases))
            versions.update(ref.upper() for ref in refs)
            provided.update(supplies)
            readmes.append({'name': name, 'base_versions': sorted(set(ref.upper() for ref in refs)),
                            'provided_versions': supplies, 'kernel_equivalence': equivalent,
                            'dependency_lines': [line.strip() for line in text.splitlines()
                                                 if any(v.upper() in line.upper() for v in refs)],
                            'equivalence_statement': next((line.strip() for line in text.splitlines()
                                                          if equivalent and 'same' in line.lower()), None)})
    return {'readmes': readmes, 'base_versions': sorted(versions), 'provided_versions': sorted(provided),
            'kernel_members': kernel_members[:64], 'readme_checked': True,
            'checksums_verified': verified}


def select_packages(model: str, firmware: str, metadata: dict, row: dict | None,
                    read_overlay) -> dict:
    """Return available packages from one archive in base/device/update order."""
    files = original_zip_files(metadata)
    names = [f['name'] for f in files]
    if len(set(names)) != len(names):
        raise ValueError('Archive contains duplicate filenames; the download target is ambiguous.')
    exact = [f for f in files if firmware_in_name(firmware, f['name'])]
    if not exact:
        # Known archive / official-row lookup can also be proved by Samsung's
        # explicit shared-kernel README, even if the external ZIP omits a build.
        exact = [f for f in files if not is_base(f) and int(f.get('size', 0)) <= MAX_OVERLAY_SIZE
                 and firmware in read_overlay(f).get('provided_versions', [])]
    if not exact and (row is None or firmware not in row['versions']):
        raise ValueError('No archive filename or Samsung firmware list exactly matches the full firmware version.')
    bases = [f for f in files if is_base(f)]
    devices = [f for f in files if is_model_overlay(f, model)]
    for f in devices[:]:
        if not is_model_overlay(f, model, read_overlay(f)):
            devices.remove(f)
    # Prefer a build-specific DTS only when it names this exact build.
    exact_devices = [f for f in devices if firmware_in_name(firmware, f['name'])]
    devices = exact_devices or [f for f in devices if f['name'].lower().endswith('_diff.zip') or not re.search(
        r'_[A-Z0-9]{8,40}(?:_|\.zip)', re.split('_opensource', f['name'], flags=re.I)[-1], re.I)]
    updates = [f for f in exact if f not in bases and f not in devices
               and not f['name'].lower().endswith('_dts.zip')]
    bases = sorted(bases, key=lambda f: f['name'].casefold())
    devices = sorted(devices, key=lambda f: f['name'].casefold())
    updates = sorted(updates, key=lambda f: f['name'].casefold())

    overlays = [(f, 'device') for f in devices] + [(f, 'update') for f in updates]
    evidence = {f['name']: read_overlay(f) for f, _ in overlays}
    dependencies = sorted({version for e in evidence.values() for version in e['base_versions']})
    dependency_warnings = []
    if len(dependencies) > 1:
        dependency_warnings.append('Source packages in this archive declare multiple base versions: ' + ', '.join(dependencies))
    if row:
        unlisted = [version for version in dependencies if version not in row['versions']]
        if unlisted:
            dependency_warnings.append('Not all README base versions appear in Samsung search results: ' + ', '.join(unlisted))

    # Narrow multiple base candidates when README dependencies or an exact
    # model-specific base identify them. If the archive still has several,
    # report all of them rather than discarding an otherwise useful archive.
    if len(bases) > 1 and dependencies:
        compatible = [f for f in bases if any(
            version.startswith(f['name'].split('_', 1)[0][3:]) for version in dependencies)]
        if compatible:
            bases = compatible
    if len(bases) > 1:
        model_bases = [f for f in bases if model_in_package(model, f['name'])]
        if model_bases:
            bases = model_bases
    bases = sorted(bases, key=lambda f: f['name'].casefold())

    selected = [(f, 'base') for f in bases] + overlays
    if not selected:
        raise ValueError('The archive contains no exportable base, model overlay, or matching firmware update package.')
    item = metadata['metadata']['identifier']
    packages = []
    for f, role in selected:
        packages.append(package_record(item, f, role, evidence.get(f['name'])))
    present_roles = {role for _, role in selected}
    missing_roles = [role for role in ('base', 'device', 'update') if role not in present_roles]
    role_names = {'base': 'full base source', 'device': 'model overlay', 'update': 'matching firmware update'}
    notes = ['Candidates still require cross-archive dependency resolution from their READMEs; listing URLs does not prove completeness.',
             'This lookup does not verify source contents, package compatibility, buildability, or device compatibility.']
    if missing_roles:
        notes.append('This archive does not provide: ' + ', '.join(role_names[role] for role in missing_roles) + '.')
    if not updates:
        notes.append('No update package filename exactly contains this firmware version; only other recognized packages are listed.')
    if len(bases) > 1:
        notes.append('The archive contains multiple base packages; all are listed for review against the source instructions.')
    if len(devices) > 1:
        notes.append('The archive contains multiple model overlays; review their region and firmware versions.')
    notes.extend(dependency_warnings)
    if not row:
        notes.append('Samsung live firmware data was unavailable; the full version match is based on the filename or an explicit README kernel-equivalence statement.')
    if not dependencies:
        notes.append('No README base-source dependency was identified; packages are ordered by filename classification. Review the source instructions.')
    return {'archive_item': item, 'archive_url': f'{ARCHIVE}/details/{item}',
            'metadata_url': f'{ARCHIVE}/metadata/{item}', 'base_versions': dependencies,
            'packages': packages, 'source_urls': ';'.join(p['url'] for p in packages),
            'missing_roles': missing_roles, 'dependency_warnings': dependency_warnings,
            'notes': notes}


def _discover_target(client: Client, model: str, firmware: str, item: str, report: dict,
                     context: dict) -> dict:
    metadata_cache = {}
    context['catalogs'] = metadata_cache
    context['metadata_sources'] = {}
    overlay_cache = context.setdefault('overlays', {})

    def inspect_overlay(item_id, entry):
        key = (item_id, entry['name'])
        if key not in overlay_cache:
            overlay_cache[key] = read_dependencies(client, item_id, entry)
        return overlay_cache[key]

    if item:
        rows = [None]
        items = [normalize_item(item)]
        report['discovery'] = {'method': 'explicit_archive_item'}
    else:
        cache_error = None
        try:
            cached_items, index = cached_archive_items(model, firmware)
            context['index'] = index
            if cached_items:
                cached_metadata = {
                    entry['archive_item']: {'metadata': {'identifier': entry['archive_item']},
                                            'files': entry['files']}
                    for entry in index['items'] if entry['archive_item'] in cached_items
                }
                metadata_cache.update(cached_metadata)
                context['metadata_sources'].update({item_id: 'repository_index' for item_id in cached_metadata})
                cached_candidates, cached_errors = [], []
                for item_id in cached_items:
                    try:
                        cached_candidates.append(select_packages(
                            model, firmware, cached_metadata[item_id], None,
                            lambda f: inspect_overlay(item_id, f)))
                    except (KeyError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
                        cached_errors.append({'archive_item': item_id, 'error': str(error)})
                if len(cached_candidates) == 1 and not cached_errors:
                    report['discovery'] = {'method': 'local_archive_index',
                                           'index_generated_at': index['generated_at'],
                                           'index_item_count': index['item_count']}
                    return cached_candidates[0]
                cache_error = ('Local index candidates did not resolve uniquely.' if not cached_errors else
                               'Local index candidate validation failed: ' + '; '.join(e['error'] for e in cached_errors))
                report['index_candidates'] = cached_candidates
                report['index_candidate_errors'] = cached_errors
                for item_id in cached_items:
                    metadata_cache.pop(item_id, None)
                    context['metadata_sources'].pop(item_id, None)
                for key in list(overlay_cache):
                    if key[0] in cached_items:
                        del overlay_cache[key]
            else:
                cache_error = 'The local index has no matching full firmware version.'
        except (ValueError, OSError, json.JSONDecodeError) as error:
            cache_error = str(error)

        print('No usable match in the local Archive.org index; trying online lookup.', flush=True)
        try:
            rows, errors = discover_rows(client, model, firmware)
            items = ['samsung-opensource-' + row['upload_id'] for row in rows]
            report['discovery'] = {'method': 'samsung_search', 'rows': rows,
                                   'request_errors': errors, 'cache_error': cache_error}
        except (ValueError, RuntimeError) as error:
            report['discovery'] = {'method': 'archive_fallback', 'samsung_error': str(error),
                                   'cache_error': cache_error,
                                   'hint_items': archive_hint_items(model), 'hint_errors': []}
            print('Samsung model/firmware lookup failed; searching Archive.org automatically.', flush=True)
            checked, items = set(), []
            for item_id in report['discovery']['hint_items']:
                try:
                    metadata = client.metadata(item_id)
                    metadata_cache[item_id] = metadata
                    checked.add(item_id)
                    if any(firmware_in_name(firmware, f['name']) for f in original_zip_files(metadata)):
                        items.append(item_id)
                except (ValueError, RuntimeError, OSError) as hint_error:
                    report['discovery']['hint_errors'].append({'archive_item': item_id, 'error': str(hint_error)})
            if not items or report['discovery']['hint_errors']:
                items += discover_archive_items(client, firmware, report, checked)
            rows = [None] * len(items)
    candidates, errors = [], []
    for item_id, row in zip(items, rows):
        try:
            metadata = metadata_cache.get(item_id) or client.metadata(item_id)
            metadata_cache[item_id] = metadata
            result = select_packages(model, firmware, metadata, row,
                                     lambda f: inspect_overlay(item_id, f))
            candidates.append(result)
        except (ValueError, RuntimeError, zipfile.BadZipFile) as error:
            errors.append({'archive_item': item_id, 'error': str(error)})
    report['candidate_errors'] = errors
    # Do not hide an unreadable candidate that could contain another match.
    if len(candidates) != 1 or errors:
        report['candidates'] = candidates
        raise ValueError('Could not resolve exactly one candidate archive. Review the candidates and errors, or specify archive_item.')
    return candidates[0]


class DependencyResolver:
    """Resolve README version edges, then insert the target model adaptation.

    A generic full ZIP has no build token. Bind it only through a same-archive
    README which explicitly requires that full version, or an official version
    row. Filename/model similarity is a discovery hint, never that binding.
    """

    def __init__(self, client, model, firmware, seed, report, context):
        self.client, self.model, self.firmware = client, model, firmware
        self.seed, self.report = seed, report
        self.catalogs = context['catalogs']
        self.overlays = context['overlays']
        self.errors, self.edges, self.discovery, self.warnings = [], [], [], []
        self.memo, self.active, self.rows = {}, [], {}
        self.root_item = seed['archive_item']
        self.metadata_sources = {item: context['metadata_sources'].get(item, 'live_metadata')
                                 for item in self.catalogs}
        for row in report.get('discovery', {}).get('rows', []):
            self.rows['samsung-opensource-' + row['upload_id']] = row
        try:
            self.index = context.get('index') or read_index(INDEX_PATH)
        except (ValueError, OSError) as error:
            self.index = {'items': []}
            self.warnings.append('Dependency index unavailable; using online fallback: ' + str(error))
        self.indexed = {entry['archive_item']: entry for entry in self.index['items']}
        self.known_models = {model} | {m for e in self.index['items'] for m in e['models']}
        for catalog in self.catalogs.values():
            for entry in original_zip_files(catalog):
                self.known_models.update(file_identity(entry['name'])[0])

    def error(self, kind, version, detail, **extra):
        record = {'kind': kind, 'version': version, 'detail': detail, **extra}
        if record not in self.errors:
            self.errors.append(record)

    def version_model(self, version):
        models = models_from_firmware([version], self.known_models)
        if len(models) != 1:
            raise ValueError('Cannot determine one model from full dependency version: ' + version)
        return next(iter(models))

    def inspect(self, item, entry):
        key = (item, entry['name'])
        if key not in self.overlays:
            self.overlays[key] = read_dependencies(self.client, item, entry)
        return self.overlays[key]

    def catalog(self, item):
        if item not in self.catalogs:
            try:
                self.catalogs[item] = self.client.metadata(item)
                self.metadata_sources[item] = 'live_metadata'
            except (ValueError, RuntimeError, OSError) as error:
                # Retain the repository-index fallback, including its hashes.
                # Overlay README downloads must still pass size/hash checks.
                if item not in self.indexed:
                    raise
                self.catalogs[item] = {'metadata': {'identifier': item},
                                       'files': self.indexed[item]['files']}
                self.metadata_sources[item] = 'repository_index_fallback'
                self.warnings.append(f'{item} live metadata failed; using repository index fallback: {error}')
        catalog = self.catalogs[item]
        names = [entry['name'] for entry in original_zip_files(catalog)]
        if len(names) != len(set(names)):
            raise ValueError('Archive contains duplicate filenames: ' + item)
        return catalog

    def record(self, item, entry, role, evidence=None):
        package = package_record(item, entry, role, evidence)
        package['metadata_source'] = self.metadata_sources.get(item, 'live_metadata')
        return package

    def refresh_preferred(self, item):
        """A cached target listing may predate a subsequently added base/diff."""
        if self.metadata_sources.get(item) != 'repository_index':
            return False
        try:
            catalog = self.client.metadata(item)
        except (ValueError, RuntimeError, OSError) as error:
            self.warnings.append(f'{item} metadata refresh after a missing dependency failed; keeping index fallback: {error}')
            return False
        entries = {entry['name']: entry for entry in original_zip_files(catalog)}
        for package in self.seed['packages']:
            if package['archive_item'] != item:
                continue
            entry = entries.get(package['name'])
            if (entry is None or int(entry.get('size', 0)) != package['bytes'] or any(
                    package.get(key) and entry.get(key) != package[key] for key in ('sha256', 'sha1', 'md5'))):
                self.error('metadata_changed', self.firmware, 'Live file metadata differs from the indexed candidate; refresh the index and retry.',
                           url=package['url'])
        self.catalogs[item] = catalog
        self.metadata_sources[item] = 'live_metadata'
        return True

    def recipes(self, version, item, witness=None):
        files = original_zip_files(self.catalog(item))
        model = self.version_model(version)
        exact = [entry for entry in files if not is_base(entry)
                 and firmware_in_name(version, entry['name'])]
        # A real provider of this version takes precedence over inferring a
        # generic full ZIP, so cyclic incremental chains cannot masquerade as bases.
        if exact:
            recipes = []
            for entry in exact:
                evidence = self.inspect(item, entry)
                role = 'device' if is_model_overlay(entry, model, evidence) else 'update'
                package = self.record(item, entry, role, evidence)
                package['selection_evidence'] = [{'kind': 'exact_firmware', 'version': version}]
                recipes.append(package)
            return recipes
        bases = [entry for entry in files if is_base(entry) and model_in_package(model, entry['name'])]
        if not bases:
            return []
        bindings = []
        if witness and witness['archive_item'] == item:
            if version in (witness.get('dependency_evidence') or {}).get('base_versions', []):
                bindings.append({'kind': 'same_archive_readme', 'required_version': version,
                                 'witness_url': witness['url'],
                                 'readmes': witness['dependency_evidence']['readmes']})
        # Read the target model patch first. Other model READMEs may attest a
        # shared base but their patches are never added to the selected stack.
        companions = [entry for entry in files if re.search(r'_(?:dts|diff)\.zip$', entry['name'], re.I)]
        companions.sort(key=lambda e: (not model_in_package(self.model, e['name']), e['name']))
        for entry in companions:
            if bindings and not model_in_package(self.model, entry['name']):
                break
            evidence = self.inspect(item, entry)
            if version in evidence['base_versions']:
                bindings.append({'kind': 'companion_readme', 'required_version': version,
                                 'witness_url': file_url(item, entry['name']), 'readmes': evidence['readmes']})
        if version in self.rows.get(item, {}).get('versions', []):
            bindings.append({'kind': 'samsung_version_row', 'required_version': version,
                             'search_url': self.rows[item]['search_url']})
        if not bindings:
            return []
        result = []
        for entry in bases:
            package = self.record(item, entry, 'base')
            package['selection_evidence'] = bindings
            result.append(package)
        return result

    @staticmethod
    def identity(package):
        for algorithm in ('sha256', 'sha1', 'md5'):
            if package.get(algorithm):
                return package['role'], algorithm, package[algorithm], package['bytes']
        return package['role'], package['url']

    def unique(self, packages, version):
        groups = {}
        for package in sorted(packages, key=lambda p: p['url']):
            groups.setdefault(self.identity(package), []).append(package)
        if len(groups) > 1:
            self.error('ambiguous_dependency', version, 'Multiple dependency candidates have different contents; they were not merged automatically.',
                       candidates=[{'url': p['url'], 'bytes': p['bytes'], 'sha1': p['sha1']}
                                   for p in packages])
            return None
        if not groups:
            return None
        alternatives = next(iter(groups.values()))
        chosen = alternatives[0]
        if len(alternatives) > 1:
            chosen['equivalent_urls'] = [p['url'] for p in alternatives[1:]]
        return chosen

    def online_candidates(self, version, model):
        trace = {'version': version, 'model': model, 'method': 'samsung_and_archive_fallback'}
        self.discovery.append(trace)
        items = set()
        try:
            rows, errors = discover_rows(self.client, model, version)
            trace['rows'], trace['request_errors'] = rows, errors
            for row in rows:
                item = 'samsung-opensource-' + row['upload_id']
                self.rows[item] = row
                items.add(item)
        except (ValueError, RuntimeError, OSError) as error:
            trace['samsung_error'] = str(error)
        for hint_model in {model, self.model}:
            items.update(archive_hint_items(hint_model))
        return items, trace

    def solve(self, version, preferred, witness):
        if version in self.active:
            self.error('cycle', version, 'README dependencies contain a cycle.', path=self.active + [version])
            return []
        if version in self.memo:
            return self.memo[version]
        if len(self.active) >= 32:
            self.error('dependency_depth', version, 'Dependency chain exceeds 32 levels; resolution stopped.')
            return []
        self.active.append(version)
        try:
            try:
                model = self.version_model(version)
            except ValueError as error:
                self.error('unknown_dependency_model', version, str(error))
                return []
            choices, checked = [], set()

            def inspect_items(items):
                for item in sorted(items):
                    if item in checked:
                        continue
                    checked.add(item)
                    try:
                        choices.extend(self.recipes(version, item, witness))
                    except (ValueError, RuntimeError, OSError, zipfile.BadZipFile) as error:
                        self.error('unreadable_dependency_candidate', version, str(error), archive_item=item)

            # Preserve the established GW7/GW8 single-archive path when its
            # README binds the base. Cross-archive resolution verifies all index
            # candidates instead of selecting the first/newest archive.
            inspect_items([preferred])
            if not choices:
                candidate_items = {entry['archive_item'] for entry in self.index['items']
                                   if version in entry['firmware_versions'] or any(
                                       is_base(f) and model_in_package(model, f['name'])
                                       for f in entry['files'])}
                self.discovery.append({'version': version, 'model': model, 'method': 'repository_index',
                                       'candidate_items': sorted(candidate_items)})
                inspect_items(candidate_items)
            if not choices and self.refresh_preferred(preferred):
                checked.discard(preferred)
                inspect_items([preferred])
            if not choices:
                items, trace = self.online_candidates(version, model)
                inspect_items(items)
                if not choices:
                    try:
                        items = discover_archive_items(self.client, version, trace, checked, base_model=model)
                        inspect_items(items)
                    except (ValueError, RuntimeError, OSError) as error:
                        trace['archive_error'] = str(error)
            chosen = self.unique(choices, version)
            if chosen is None:
                if not choices:
                    self.error('missing_dependency', version, 'No full dependency was confirmed by a README or Samsung firmware table.',
                               model=model, checked_items=sorted(checked))
                self.memo[version] = []
                return []
            stack = self.expand(chosen, version)
            self.memo[version] = stack
            return stack
        finally:
            self.active.pop()

    def expand(self, package, version):
        stack = []
        refs = (package.get('dependency_evidence') or {}).get('base_versions', [])
        if len(refs) > 1:
            self.error('ambiguous_readme_dependency', version, 'An overlay declares multiple base versions; its dependency chain is ambiguous.',
                       url=package['url'], required_versions=refs)
        if package['role'] != 'base' and not refs:
            self.error('missing_readme_dependency', version, 'The overlay does not provide a verifiable base version in its kernel README.',
                       url=package['url'])
        for required in refs:
            providers = self.solve(required, package['archive_item'], package)
            stack.extend(providers)
            self.edges.append({'required_by': package['url'], 'required_version': required,
                               'providers': [p['url'] for p in providers],
                               'readmes': package['dependency_evidence']['readmes']})
        return self.deduplicate(stack + [package])

    def model_candidates(self, items, checked):
        choices = []
        for item in sorted(items):
            if item in checked:
                continue
            checked.add(item)
            try:
                for entry in original_zip_files(self.catalog(item)):
                    if not is_model_overlay(entry, self.model):
                        continue
                    evidence = self.inspect(item, entry)
                    if not is_model_overlay(entry, self.model, evidence):
                        continue
                    refs = evidence['base_versions']
                    if not refs or not all(self.memo.get(ref) for ref in refs):
                        continue
                    versions = set(evidence.get('provided_versions', [])) | set(file_identity(entry['name'])[1])
                    model_versions = [v for v in versions if v.startswith(self.model[3:])]
                    if model_versions and not any(v[len(self.model[3:]):][:2] ==
                                                  self.firmware[len(self.model[3:]):][:2] for v in model_versions):
                        continue
                    package = self.record(item, entry, 'device', evidence)
                    package['selection_evidence'] = [{'kind': 'model_readme_dependency',
                                                       'model': self.model, 'required_versions': refs}]
                    choices.append(package)
            except (ValueError, RuntimeError, OSError, zipfile.BadZipFile) as error:
                self.error('unreadable_model_candidate', self.firmware, str(error), archive_item=item)
        return choices

    def find_model_overlay(self, stack, needed):
        checked = set()
        choices = self.model_candidates({p['archive_item'] for p in stack} | {self.root_item}, checked)
        if choices or not needed:
            return choices
        # Some variants publish their diff in a third archive, separate from
        # both the shared base and the requested firmware update.
        items = {e['archive_item'] for e in self.index['items']
                 if any(is_model_overlay(f, self.model) for f in e['files'])}
        trace = {'method': 'model_overlay_index', 'model': self.model, 'candidate_items': sorted(items),
                 'required_versions': sorted(self.memo)}
        self.discovery.append(trace)
        choices = self.model_candidates(items, checked)
        if choices:
            return choices
        items = set(archive_hint_items(self.model))
        try:
            rows, errors = discover_rows(self.client, self.model, '')
            trace['rows'], trace['request_errors'] = rows, errors
            items.update('samsung-opensource-' + row['upload_id'] for row in rows)
        except (ValueError, RuntimeError, OSError) as error:
            trace['samsung_error'] = str(error)
        choices = self.model_candidates(items, checked)
        if not choices:
            try:
                items = discover_archive_items(self.client, '', trace, checked, patch_model=self.model)
                choices = self.model_candidates(items, checked)
            except (ValueError, RuntimeError, OSError) as error:
                trace['archive_error'] = str(error)
        return choices

    @staticmethod
    def deduplicate(packages):
        return list({package['url']: package for package in packages}.values())

    def finish(self):
        roots = [p for p in self.seed['packages'] if p['role'] == 'update']
        stack = []
        self.active = [self.firmware]
        if roots:
            chosen = self.unique(roots, self.firmware)
            if chosen:
                chosen['selection_evidence'] = [{'kind': 'target_firmware', 'version': self.firmware}]
                stack = self.expand(chosen, self.firmware)
        else:
            devices = [p for p in self.seed['packages'] if p['role'] == 'device']
            if devices:
                for device in devices:
                    for ref in device['dependency_evidence']['base_versions']:
                        stack.extend(self.solve(ref, device['archive_item'], device))
            else:
                self.active = []
                stack = self.solve(self.firmware, self.root_item, None)
        self.active = []
        stack = self.deduplicate(stack)
        bases = [p for p in stack if p['role'] == 'base']
        needs_device = (not any(model_in_package(self.model, p['name']) for p in bases)
                        and (bool(bases) or any(not v.startswith(self.model[3:])
                                               for v in self.seed['base_versions'])))
        device_choices = self.find_model_overlay(stack, needs_device and bool(bases))
        if device_choices:
            device = self.unique(device_choices, self.firmware)
            if device:
                providers = self.deduplicate([p for ref in device['dependency_evidence']['base_versions']
                                               for p in self.memo.get(ref, [])])
                after = max((i for i, p in enumerate(stack) if p['url'] in {p['url'] for p in providers}), default=-1)
                if device['url'] not in {p['url'] for p in stack}:
                    stack.insert(after + 1, device)
                self.edges.extend({'required_by': device['url'], 'required_version': ref,
                                   'providers': [p['url'] for p in self.memo.get(ref, [])],
                                   'readmes': device['dependency_evidence']['readmes']}
                                  for ref in device['dependency_evidence']['base_versions'])
        present = {p['role'] for p in stack}
        missing_roles = ['base'] if 'base' not in present else []
        if not roots and any(p['role'] == 'device' for p in self.seed['packages']):
            covered = any(firmware_in_name(self.firmware, p['name']) or self.firmware in
                          (p.get('dependency_evidence') or {}).get('provided_versions', [])
                          for p in stack if p['role'] != 'base')
            if not covered:
                missing_roles.append('update')
                self.error('missing_firmware_provider', self.firmware,
                           'Samsung lists the target firmware, but the base/model package does not prove it includes that version; a matching firmware update is missing.')
        if needs_device and 'device' not in present:
            missing_roles.append('device')
            self.error('missing_model_overlay', self.firmware, 'No target model diff/DTS package matching the resolved base version was found.', model=self.model)
        missing_roles = [role for role in ('base', 'device', 'update') if role in missing_roles]
        if not bases:
            self.error('missing_base', self.firmware, 'The dependency chain did not resolve to a complete base package.')
        for package in stack:
            if package['bytes'] <= 0:
                self.error('missing_metadata', self.firmware, 'The selected file has no valid size metadata.', url=package['url'])
            package.setdefault('metadata_source', self.metadata_sources.get(package['archive_item'], 'live_metadata'))
        complete = not self.errors
        return {**self.seed, 'packages': stack, 'source_urls': ';'.join(p['url'] for p in stack) if complete else '',
                'complete': complete, 'missing_roles': missing_roles,
                'archive_items': list(dict.fromkeys(p['archive_item'] for p in stack)),
                'base_versions': sorted({edge['required_version'] for edge in self.edges}),
                'dependencies': self.edges, 'dependency_discovery': self.discovery,
                'resolution_errors': self.errors, 'dependency_warnings': self.warnings,
                'notes': ['Source inputs are ordered by README dependencies.' if complete else
                          'Dependency resolution is incomplete. Only recognized packages are listed; source_urls is not build-ready.',
                          'The full base source was not downloaded. A closed dependency chain does not prove kernel build, driver ABI, or device compatibility.',
                          'Archive.org checksums verify mirrored file contents; they are not Samsung signature verification.', *self.warnings]}


def resolve(client: Client, model: str, firmware: str, item: str, report: dict) -> dict:
    context = {}
    seed = _discover_target(client, model, firmware, item, report, context)
    return DependencyResolver(client, model, firmware, seed, report, context).finish()


def markdown(value) -> str:
    return html.escape(str(value)).replace('|', '&#124;').replace('`', '&#96;').replace('\r', '').replace('\n', ' ')


def summary(report: dict) -> str:
    lines = ['# Samsung Open Source Link Report', '',
             f"Model: **{markdown(report['model'])}** | Firmware: **{markdown(report['firmware'])}**", '']
    if report['status'] == 'failed':
        lines += ['**Lookup failed:** ' + markdown(report['error']), '',
                  'No build-ready `source_urls` were generated.']
        for candidate in report.get('candidates', []):
            lines += ['', f"Candidate archive: [{candidate['archive_item']}]({candidate['archive_url']})"]
        for error in report.get('candidate_errors', []):
            lines += ['', f"- {markdown(error['archive_item'])}: {markdown(error['error'])}"]
        if report.get('archive_scan'):
            scan = report['archive_scan']
            lines += ['', f"Archive.org scan: {scan['checked_items']}/{scan['total_items']} items checked; "
                      f"{scan['error_count']} request error(s)."]
    else:
        result = report['result']
        complete = result.get('complete', True)
        lines += [f"Target archive: [{result['archive_item']}]({result['archive_url']})", '',
                  '**Dependency resolution complete** (build not verified).' if complete else '**Dependency resolution incomplete; these inputs are not ready for a full build.**', '',
                  'Source package order:', '',
                  '| Order | Role | Archive / direct download | Size | Available checksums |', '| --- | --- | --- | --- | --- |']
        roles = {'base': 'Full base source', 'device': 'Model overlay', 'update': 'Firmware update'}
        for i, package in enumerate(result['packages'], 1):
            checksums = '<br>'.join(f"{key}: {markdown(package[key])}" for key in ('sha256', 'sha1', 'md5') if package.get(key)) or 'Not provided'
            lines.append(f"| {i} | {roles[package['role']]} | {markdown(package.get('archive_item', result['archive_item']))}<br>[{markdown(package['name'])}]({package['url']}) | {package['bytes']:,} B | {checksums} |")
        if complete:
            lines += ['', '## Build input: `source_urls`', '', 'Copy this semicolon-separated value into the build workflow:', '', '```text', result['source_urls'], '```', '']
        else:
            lines += ['', '`source-urls.txt` was not generated; the Actions `source_urls` output is empty.', '']
        if result.get('missing_roles'):
            lines += ['Missing package roles: ' + ', '.join(result['missing_roles']) + '.', '']
        for error in result.get('resolution_errors', []):
            lines += [f"- **{markdown(error['kind'])}** `{markdown(error['version'])}`: {markdown(error['detail'])}"]
            for candidate in error.get('candidates', []):
                lines += [f"  - {markdown(candidate['url'])}"]
        if result.get('dependencies'):
            lines += ['', '## README dependency evidence', '']
            for edge in result['dependencies']:
                lines += [f"- `{markdown(edge['required_version'])}` ← {markdown(edge['required_by'])}"]
                for readme in edge['readmes']:
                    if edge['required_version'] in readme['base_versions']:
                        lines += [f"  - `{markdown(readme['name'])}`: " + markdown('; '.join(readme.get('dependency_lines', [])))]
            for package in result['packages']:
                evidence = package.get('dependency_evidence') or {}
                for readme in evidence.get('readmes', []):
                    if readme.get('kernel_equivalence') and report['firmware'] in readme.get('provided_versions', []):
                        lines += [f"- `{markdown(readme['name'])}` lists `{markdown(report['firmware'])}` as a shared kernel source version: "
                                  + markdown(readme['equivalence_statement']) + '; archive members: '
                                  + markdown(', '.join(evidence.get('kernel_members', [])))]
                for evidence in package.get('selection_evidence', []):
                    if evidence.get('witness_url'):
                        lines += [f"- Base package `{markdown(package['name'])}` is linked to `{markdown(evidence['required_version'])}` by {markdown(evidence['witness_url'])}."]
        if result['base_versions']:
            lines += ['README-required base source versions: ' + ', '.join(f'`{v}`' for v in result['base_versions']) + '.', '']
        discovery = report['discovery']
        if discovery.get('method') == 'local_archive_index':
            lines += [f"Discovery used the repository Archive.org index first (generated {markdown(discovery['index_generated_at'])}).", '']
        elif discovery.get('method') == 'archive_fallback':
            lines += ['Samsung search was unavailable; the match was resolved using Archive.org file lists and package READMEs.', '']
        for row in discovery.get('rows', []):
            lines += [f"Samsung index: [model/firmware lookup]({row['search_url']}), upload ID `{row['upload_id']}`.", '']
        lines += ['- ' + markdown(note) for note in result['notes']]
    samsung_error = report.get('discovery', {}).get('samsung_error')
    if samsung_error:
        lines += ['', '<details><summary>Samsung search error details (Archive.org fallback attempted)</summary>', '',
                  '```text', samsung_error.replace('```', ''), '```', '', '</details>']
    return '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default=os.environ.get('MODEL', ''))
    parser.add_argument('--firmware', default=os.environ.get('FIRMWARE', ''))
    parser.add_argument('--archive-item', default=os.environ.get('ARCHIVE_ITEM', ''))
    parser.add_argument('--output', type=Path, default=Path('dist/source-links'))
    args = parser.parse_args()
    report = {'model': args.model.strip().upper(), 'firmware': args.firmware.strip().upper(), 'status': 'failed'}
    try:
        model, firmware = validate_inputs(args.model, args.firmware)
        report['result'] = resolve(Client(), model, firmware, args.archive_item, report)
        report['status'] = 'success' if report['result']['complete'] else 'incomplete'
    except (ValueError, RuntimeError, OSError, zipfile.BadZipFile) as error:
        report['error'] = str(error)
    args.output.mkdir(parents=True, exist_ok=True)
    # A failed rerun must not leave a previous successful set of links behind.
    url_file = args.output / 'source-urls.txt'
    url_file.unlink(missing_ok=True)
    write_json(args.output / 'source-links.json', report)
    rendered = summary(report)
    (args.output / 'summary.md').write_text(rendered, encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as stream:
            stream.write(rendered)
    if os.environ.get('GITHUB_OUTPUT'):
        result = report.get('result', {})
        with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as stream:
            stream.write(f"status={report['status']}\ncomplete={str(report['status'] == 'success').lower()}\n"
                         f"source_urls={result.get('source_urls', '')}\narchive_item={result.get('archive_item', '')}\n"
                         f"archive_items={';'.join(result.get('archive_items', []))}\n")
    if report['status'] == 'success':
        result = report['result']
        url_file.write_text(result['source_urls'] + '\n', encoding='utf-8')
        print(result['source_urls'])
        return 0
    print('Source link lookup failed: ' + report.get('error', 'Dependencies are incomplete; see source-links.json and summary.md.'), file=sys.stderr)
    return 2 if report['status'] == 'incomplete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
