#!/usr/bin/env python3
"""Refresh the retrospective ClinicalTrials.gov records used by ModelBench V1.

This is an explicit, reviewable development-data operation.  The generated
records are current registry snapshots and therefore cannot establish what was
known at a historical trial's planning cutoff.  They must never be promoted to
Tier A source evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
import urllib.request
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

_CTGOV_ENDPOINT = 'https://clinicaltrials.gov/api/v2/studies/{registry_id}?format=json'
_ALLOWED_OVERALL_STATUSES = frozenset({'ACTIVE_NOT_RECRUITING', 'COMPLETED'})
_RAW_CACHE_MARKER_NAME = '.simreplay-ctgov-cache.json'
_RAW_CACHE_MARKER_PAYLOAD = b'{"schema_version":"simreplay.modelbench-ctgov-raw-cache.v1"}\n'
_ENDPOINT_PATTERN = re.compile(
    r'(?i)(efficacy|incidence|occurrence|case|episode|disease|infection|gastroenteritis|illness|fever|'
    r'clinical malaria|hospital|confirmed|pneumonia|diarrhea|typhoid|cholera|cervical|warts)'
)

# The selection is deliberately explicit.  It favors randomized, parallel,
# preventive vaccine studies with clinical disease endpoints and broad pathogen
# and platform coverage.  Inclusion is only provisional curation for a public
# development set; it is not an independent clinical/statistical review.
_SELECTION: tuple[tuple[str, str, str, str], ...] = (
    ('ad26-rsv-pref', 'NCT04908683', 'RSV lower respiratory tract disease', 'non-replicating viral vector'),
    ('ad5-ncov', 'NCT04526990', 'symptomatic COVID-19', 'non-replicating viral vector'),
    ('arct154', 'NCT05012943', 'symptomatic COVID-19', 'self-amplifying mRNA'),
    ('bbibp-corv', 'NCT04510207', 'symptomatic COVID-19', 'inactivated whole-virus'),
    ('capita-pcv13', 'NCT00744263', 'pneumococcal community-acquired pneumonia', 'polysaccharide conjugate'),
    ('cervarix-patricia', 'NCT00122681', 'HPV-associated cervical precancer', 'adjuvanted virus-like particle'),
    ('clover-cdi', 'NCT03090191', 'Clostridioides difficile infection', 'toxoid'),
    ('compas-pcv10', 'NCT00466947', 'pneumococcal pneumonia and acute otitis media', 'polysaccharide conjugate'),
    ('coronavac', 'NCT04456595', 'symptomatic COVID-19', 'inactivated whole-virus'),
    ('cvncov', 'NCT04652102', 'symptomatic COVID-19', 'mRNA'),
    ('cyd-tdv-latam', 'NCT01374516', 'symptomatic dengue', 'live attenuated chimeric virus'),
    ('dr5001', 'NCT00382408', 'febrile adenovirus acute respiratory disease', 'live oral virus'),
    ('etec-patch', 'NCT00993681', "travelers' diarrhea", 'transcutaneous recombinant protein'),
    ('ev71-01507857', 'NCT01507857', 'EV71-associated hand, foot and mouth disease', 'inactivated whole-virus'),
    ('ev71-01508247', 'NCT01508247', 'EV71-associated disease', 'inactivated whole-virus'),
    ('expec9v', 'NCT04899336', 'invasive extraintestinal pathogenic Escherichia coli disease', 'bioconjugate'),
    ('flublok-qiv', 'NCT02285998', 'laboratory-confirmed influenza', 'recombinant protein'),
    ('flublok-tiv', 'NCT00539981', 'culture-confirmed influenza-like illness', 'recombinant protein'),
    ('gardasil-future', 'NCT00092521', 'HPV-associated cervical precancer and genital warts', 'virus-like particle'),
    ('gardasil9', 'NCT00543543', 'HPV-associated anogenital disease', 'virus-like particle'),
    ('gsk-adj-flu', 'NCT00753272', 'laboratory-confirmed influenza', 'adjuvanted inactivated virus'),
    ('gsk-qiv-child', 'NCT01439360', 'laboratory-confirmed influenza', 'inactivated split virus'),
    ('herpevac', 'NCT00057330', 'genital herpes disease', 'adjuvanted recombinant protein'),
    ('kolkata-ocv', 'NCT00289224', 'culture-confirmed cholera', 'killed whole-cell oral'),
    ('mf59-aqiv', 'NCT02587221', 'laboratory-confirmed influenza', 'adjuvanted inactivated virus'),
    ('mosaico', 'NCT03964415', 'HIV-1 acquisition', 'protein plus viral-vector prime-boost'),
    ('norovirus-bivalent', 'NCT05916326', 'moderate or severe norovirus gastroenteritis', 'virus-like particle'),
    ('nvx-cov2373', 'NCT04583995', 'symptomatic COVID-19', 'adjuvanted recombinant protein nanoparticle'),
    ('r21', 'NCT04704830', 'clinical Plasmodium falciparum malaria', 'adjuvanted virus-like particle'),
    ('rotateq-developing', 'NCT00362648', 'severe rotavirus gastroenteritis', 'live oral reassortant'),
    ('rotarix-africa', 'NCT00241644', 'severe rotavirus gastroenteritis', 'live attenuated oral'),
    ('rsvpref-maternal', 'NCT04424316', 'infant RSV lower respiratory tract illness', 'recombinant protein'),
    ('rtss', 'NCT00866619', 'clinical Plasmodium falciparum malaria', 'adjuvanted virus-like particle'),
    ('rv144', 'NCT00223080', 'HIV-1 acquisition', 'protein plus viral-vector prime-boost'),
    ('rv3-bb', 'NCT04185545', 'severe rotavirus gastroenteritis', 'live attenuated oral'),
    ('scb2019', 'NCT04672395', 'symptomatic COVID-19', 'adjuvanted recombinant protein'),
    ('strive-ebola', 'NCT02378753', 'Ebola virus disease', 'replicating viral vector'),
    ('tak003', 'NCT02747927', 'symptomatic dengue', 'live attenuated virus'),
    ('typbar-tcv', 'NCT03299426', 'blood-culture-confirmed typhoid fever', 'polysaccharide conjugate'),
    ('varicella-china', 'NCT02981836', 'varicella', 'live attenuated virus'),
    ('vero-flu', 'NCT00800605', 'culture-confirmed influenza', 'inactivated split virus'),
    ('vpm1002', 'NCT04351685', 'Mycobacterium tuberculosis infection', 'recombinant live bacterial'),
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--catalog-output',
        type=Path,
        default=Path('src/simreplay/data/modelbench_v1_registry/catalog.json'),
        help='contact-free normalized catalog committed to the public repository',
    )
    parser.add_argument(
        '--raw-cache-root',
        type=Path,
        required=True,
        help='non-repository directory for terms-governed raw API responses',
    )
    parser.add_argument(
        '--accept-clinicaltrials-gov-terms',
        action='store_true',
        help='confirm review and acceptance of the current ClinicalTrials.gov data terms',
    )
    parser.add_argument('--replace', action='store_true', help='replace the existing catalog and private raw cache')
    return parser.parse_args()


def _mapping(value: object, *, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f'ClinicalTrials.gov record is missing {label}')
    return cast(dict[str, Any], value)


def _list(value: object, *, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f'ClinicalTrials.gov record is missing {label}')
    return value


def _partial_date(value: str) -> date:
    parts = value.split('-')
    normalized = f'{value}-01-01' if len(parts) == 1 else f'{value}-01' if len(parts) == 2 else value
    return date.fromisoformat(normalized)


def _extract_entry(
    *,
    anchor_id: str,
    registry_id: str,
    pathogen_or_condition: str,
    vaccine_platform: str,
    payload: bytes,
    retrieved_at: datetime,
) -> dict[str, object]:
    raw = json.loads(payload)
    protocol = _mapping(raw.get('protocolSection'), label='protocolSection')
    identification = _mapping(protocol.get('identificationModule'), label='identificationModule')
    design = _mapping(protocol.get('designModule'), label='designModule')
    design_info = _mapping(design.get('designInfo'), label='designInfo')
    status = _mapping(protocol.get('statusModule'), label='statusModule')
    arms = _mapping(protocol.get('armsInterventionsModule'), label='armsInterventionsModule')
    outcomes = _mapping(protocol.get('outcomesModule'), label='outcomesModule')
    if identification.get('nctId') != registry_id:
        raise ValueError(f'{registry_id}: endpoint returned a different registry ID')
    overall_status = status.get('overallStatus')
    if overall_status not in _ALLOWED_OVERALL_STATUSES:
        raise ValueError(f'{registry_id}: study is neither completed nor primary-complete with follow-up active')
    if design.get('studyType') != 'INTERVENTIONAL':
        raise ValueError(f'{registry_id}: study is not interventional')
    if design_info.get('allocation') != 'RANDOMIZED' or design_info.get('interventionModel') != 'PARALLEL':
        raise ValueError(f'{registry_id}: study is not randomized parallel-group')
    if design_info.get('primaryPurpose') != 'PREVENTION':
        raise ValueError(f'{registry_id}: primary purpose is not prevention')
    enrollment = _mapping(design.get('enrollmentInfo'), label='enrollmentInfo').get('count')
    if not isinstance(enrollment, int) or isinstance(enrollment, bool) or not 500 <= enrollment <= 100_000:
        raise ValueError(f'{registry_id}: enrollment is outside the supported 500..100000 range')
    arm_groups = _list(arms.get('armGroups'), label='armGroups')
    if len(arm_groups) < 2:
        raise ValueError(f'{registry_id}: fewer than two registry arms')
    interventions = _list(arms.get('interventions'), label='interventions')
    if not any(isinstance(item, dict) and item.get('type') == 'BIOLOGICAL' for item in interventions):
        raise ValueError(f'{registry_id}: no biological intervention')
    primary_outcomes = _list(outcomes.get('primaryOutcomes'), label='primaryOutcomes')
    endpoint_index = next(
        (
            index
            for index, item in enumerate(primary_outcomes)
            if isinstance(item, dict)
            and isinstance(item.get('measure'), str)
            and _ENDPOINT_PATTERN.search(item['measure'])
        ),
        None,
    )
    if endpoint_index is None:
        raise ValueError(f'{registry_id}: no provisionally eligible clinical disease endpoint')
    endpoint = primary_outcomes[endpoint_index]
    assert isinstance(endpoint, dict)
    title = identification.get('briefTitle') or identification.get('officialTitle')
    if not isinstance(title, str) or not title:
        raise ValueError(f'{registry_id}: missing title')
    start = _mapping(status.get('startDateStruct'), label='startDateStruct').get('date')
    primary_completion = _mapping(status.get('primaryCompletionDateStruct'), label='primaryCompletionDateStruct').get(
        'date'
    )
    last_update = _mapping(status.get('lastUpdatePostDateStruct'), label='lastUpdatePostDateStruct').get('date')
    if not all(isinstance(value, str) and value for value in (start, primary_completion, last_update)):
        raise ValueError(f'{registry_id}: missing study dates')
    assert isinstance(primary_completion, str)
    if _partial_date(primary_completion) > retrieved_at.date():
        raise ValueError(f'{registry_id}: primary completion is after snapshot retrieval')
    return {
        'anchor_id': anchor_id,
        'registry_id': registry_id,
        'pathogen_or_condition': pathogen_or_condition,
        'vaccine_platform': vaccine_platform,
        'title': title,
        'source_url': _CTGOV_ENDPOINT.format(registry_id=registry_id),
        'artifact_relative_path': f'ctgov/{registry_id}.json',
        'artifact_sha256': hashlib.sha256(payload).hexdigest(),
        'byte_count': len(payload),
        'retrieved_at': retrieved_at.isoformat().replace('+00:00', 'Z'),
        'record_last_update_post_date': last_update,
        'overall_status': overall_status,
        'study_start_date': start,
        'primary_completion_date': primary_completion,
        'enrollment_count': enrollment,
        'clinical_endpoint_locator': f'protocolSection.outcomesModule.primaryOutcomes[{endpoint_index}].measure',
        'clinical_endpoint_measure': endpoint['measure'],
        'curation_status': 'provisional_transparent_development',
        'prospective_source_witnessed': False,
    }


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={'User-Agent': 'SimReplay-ModelBench-anchor-refresh/1.0'},
        method='GET',
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed CT.gov HTTPS endpoint
        if response.geturl() != url:
            raise ValueError(f'ClinicalTrials.gov redirected exact study endpoint: {url}')
        payload = response.read(5_000_001)
    if not 2 <= len(payload) <= 5_000_000:
        raise ValueError(f'ClinicalTrials.gov response has invalid size: {url}')
    return payload


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def _path_lexists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _directory_open_flags() -> int:
    return os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)


def _path_lexists_at(directory_fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _open_staging_directories(staged_root: Path) -> tuple[int, int, int]:
    """Create and open staging through stable, no-follow directory descriptors."""

    if staged_root.name in {'', '.', '..'}:
        raise ValueError('raw-cache staging path has an invalid final component')
    parent = staged_root.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError('raw-cache parent must be an existing real directory')
    parent_fd = os.open(parent, _directory_open_flags())
    root_fd: int | None = None
    try:
        os.mkdir(staged_root.name, mode=0o700, dir_fd=parent_fd)
        root_fd = os.open(staged_root.name, _directory_open_flags(), dir_fd=parent_fd)
        os.mkdir('ctgov', mode=0o700, dir_fd=root_fd)
        ctgov_fd = os.open('ctgov', _directory_open_flags(), dir_fd=root_fd)
    except BaseException:
        if root_fd is not None:
            os.close(root_fd)
        os.close(parent_fd)
        raise
    return parent_fd, root_fd, ctgov_fd


def _atomic_write_at(directory_fd: int, filename: str, payload: bytes) -> None:
    """Atomically write one basename without resolving a mutable parent path."""

    if Path(filename).name != filename or filename in {'', '.', '..'}:
        raise ValueError('raw-cache filename must be a single safe path component')
    temporary_name = f'.{filename}.{secrets.token_hex(12)}'
    descriptor = os.open(
        temporary_name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0),
        0o600,
        dir_fd=directory_fd,
    )
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    except BaseException:
        try:
            os.unlink(temporary_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        raise


def _commit_staged_raw_cache_at(
    parent_fd: int,
    *,
    staged_name: str,
    destination_name: str,
    backup_name: str,
) -> bool:
    """Install a staged sibling using one stable parent descriptor."""

    names = (staged_name, destination_name, backup_name)
    if any(Path(name).name != name or name in {'', '.', '..'} for name in names):
        raise ValueError('raw-cache commit names must be safe sibling components')
    staged_status = os.stat(staged_name, dir_fd=parent_fd, follow_symlinks=False)
    if not stat.S_ISDIR(staged_status.st_mode):
        raise ValueError('raw-cache staging path must remain a real directory')
    if _path_lexists_at(parent_fd, backup_name):
        raise ValueError(f'raw-cache backup path already exists: {backup_name}')
    previous_cache = _path_lexists_at(parent_fd, destination_name)
    if previous_cache:
        os.replace(destination_name, backup_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    try:
        os.replace(staged_name, destination_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
    except BaseException:
        if previous_cache and not _path_lexists_at(parent_fd, destination_name):
            os.replace(backup_name, destination_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        raise
    return previous_cache


def _commit_staged_raw_cache(staged_root: Path, destination: Path, backup: Path) -> Path | None:
    """Atomically install a staged cache without traversing or deleting the previous path."""

    if not (staged_root.parent == destination.parent == backup.parent):
        raise ValueError('raw-cache staging, destination, and backup must be siblings')
    parent = staged_root.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError('raw-cache parent must be an existing real directory')
    parent_fd = os.open(parent, _directory_open_flags())
    try:
        previous_cache = _commit_staged_raw_cache_at(
            parent_fd,
            staged_name=staged_root.name,
            destination_name=destination.name,
            backup_name=backup.name,
        )
    finally:
        os.close(parent_fd)
    return backup if previous_cache else None


def _validate_replaceable_raw_cache(root: Path, *, repository_root: Path) -> None:
    if root.is_symlink():
        raise ValueError('refusing to replace a raw cache through a symlink')
    resolved = root.resolve()
    home = Path.home().resolve()
    repository = repository_root.resolve()
    if (
        resolved == Path(resolved.anchor)
        or resolved == home
        or resolved.is_relative_to(repository)
        or repository.is_relative_to(resolved)
    ):
        raise ValueError('refusing to replace a filesystem root, home, repository, or repository ancestor')
    marker = resolved / _RAW_CACHE_MARKER_NAME
    if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != _RAW_CACHE_MARKER_PAYLOAD:
        raise ValueError('refusing to replace a raw cache without the exact SimReplay ownership marker')
    for path in resolved.rglob('*'):
        if path.is_symlink():
            raise ValueError('refusing to replace a raw cache containing symlinks')
        relative = path.relative_to(resolved)
        if relative.parts[0] not in {_RAW_CACHE_MARKER_NAME, 'catalog.json', 'ctgov'}:
            raise ValueError('refusing to replace a raw cache containing unrelated files')
        if len(relative.parts) > 1 and (
            relative.parts[0] != 'ctgov' or len(relative.parts) != 2 or path.suffix != '.json' or not path.is_file()
        ):
            raise ValueError('refusing to replace a malformed raw-cache layout')


def main() -> int:
    arguments = _arguments()
    if not arguments.accept_clinicaltrials_gov_terms:
        raise SystemExit(
            'review https://clinicaltrials.gov/about-site/terms-conditions and pass '
            '--accept-clinicaltrials-gov-terms before downloading'
        )
    repository_root = Path(__file__).resolve().parents[1]
    catalog_output = arguments.catalog_output.resolve()
    raw_cache_root = arguments.raw_cache_root.expanduser().absolute()
    resolved_raw_cache_root = raw_cache_root.resolve()
    if resolved_raw_cache_root == repository_root or resolved_raw_cache_root.is_relative_to(repository_root):
        raise SystemExit('raw ClinicalTrials.gov cache must remain outside the public repository')
    if catalog_output.exists() and not arguments.replace:
        raise SystemExit(f'catalog already exists; pass --replace to refresh: {catalog_output}')
    if _path_lexists(raw_cache_root) and not arguments.replace:
        raise SystemExit(f'raw cache already exists; pass --replace to refresh: {raw_cache_root}')
    if _path_lexists(raw_cache_root):
        try:
            _validate_replaceable_raw_cache(raw_cache_root, repository_root=repository_root)
        except ValueError as error:
            raise SystemExit(str(error)) from error
    if (
        len(_SELECTION) != 42
        or len({item[0] for item in _SELECTION}) != 42
        or len({item[1] for item in _SELECTION}) != 42
    ):
        raise SystemExit('ModelBench V1 selection must contain 42 unique anchor and registry IDs')
    retrieved_at = datetime.now(UTC).replace(microsecond=0)
    staged_raw_root = raw_cache_root.with_name(f'.{raw_cache_root.name}.staging')
    backup_raw_root = raw_cache_root.with_name(
        f'.{raw_cache_root.name}.replaced-{retrieved_at.strftime("%Y%m%dT%H%M%SZ")}'
    )
    if _path_lexists(staged_raw_root):
        raise SystemExit(f'stale raw-cache staging directory exists: {staged_raw_root}')
    if _path_lexists(backup_raw_root):
        raise SystemExit(f'raw-cache backup path already exists: {backup_raw_root}')
    raw_cache_root.parent.mkdir(parents=True, exist_ok=True)
    try:
        parent_fd, staging_fd, ctgov_fd = _open_staging_directories(staged_raw_root)
    except (OSError, ValueError) as error:
        raise SystemExit(f'cannot create safe raw-cache staging directory: {error}') from error
    entries: list[dict[str, object]] = []
    try:
        for anchor_id, registry_id, condition, platform in _SELECTION:
            source_url = _CTGOV_ENDPOINT.format(registry_id=registry_id)
            payload = _fetch(source_url)
            entry = _extract_entry(
                anchor_id=anchor_id,
                registry_id=registry_id,
                pathogen_or_condition=condition,
                vaccine_platform=platform,
                payload=payload,
                retrieved_at=retrieved_at,
            )
            _atomic_write_at(ctgov_fd, f'{registry_id}.json', payload)
            entries.append(entry)
        entries.sort(key=lambda item: str(item['anchor_id']))
        catalog = {
            'schema_version': 'simreplay.modelbench-registry-anchor-bank.v1.0',
            'retrieved_at': retrieved_at.isoformat().replace('+00:00', 'Z'),
            'source_authority': 'ClinicalTrials.gov API v2',
            'selection_policy': (
                'provisional retrospective development curation: completed or primary-complete follow-up-active '
                'randomized parallel preventive biological studies with enrollment 500..100000 and a registry '
                'clinical-disease endpoint'
            ),
            'prospective_tier_a_anchor_count': 0,
            'entries': entries,
        }
        catalog_payload = (json.dumps(catalog, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode()
        _atomic_write_at(staging_fd, _RAW_CACHE_MARKER_NAME, _RAW_CACHE_MARKER_PAYLOAD)
        _atomic_write_at(staging_fd, 'catalog.json', catalog_payload)
        replaced_existing_cache = _commit_staged_raw_cache_at(
            parent_fd,
            staged_name=staged_raw_root.name,
            destination_name=raw_cache_root.name,
            backup_name=backup_raw_root.name,
        )
    finally:
        os.close(ctgov_fd)
        os.close(staging_fd)
        os.close(parent_fd)
    replaced_cache = backup_raw_root if replaced_existing_cache else None
    _atomic_write(catalog_output, catalog_payload)
    print(
        json.dumps(
            {
                'anchor_count': len(entries),
                'catalog_output': str(catalog_output),
                'raw_cache_root': str(raw_cache_root),
                'replaced_raw_cache_backup': None if replaced_cache is None else str(replaced_cache),
                'raw_cache_distributable': False,
                'retrieved_at': catalog['retrieved_at'],
            }
        )
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
