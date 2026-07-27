from __future__ import annotations

import json
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.modelbench_egress_proxy import (
    normalize_exact_host,
    parse_client_hello_sni,
    parse_connect_authority,
    resolve_global_addresses,
)
from simreplay.modelbench_harness import (
    HarnessExecutionPlan,
    HarnessKind,
    HarnessRunRequest,
)
from simreplay.modelbench_isolation import (
    DockerIsolatedHarnessExecutor,
    DockerIsolationContract,
    assert_isolated_network_inspection,
    build_docker_isolation_plan,
    prepare_isolation_directories,
)


def _contract(**overrides: object) -> DockerIsolationContract:
    values: dict[str, object] = {
        'worker_image': f'sha256:{"a" * 64}',
        'broker_image': f'sha256:{"b" * 64}',
        'container_executable': '/usr/bin/codex',
        'allowed_connect_hosts': ('api.openai.com',),
    }
    values.update(overrides)
    return DockerIsolationContract.model_validate(values)


def _request_and_plan(public: Path) -> tuple[HarnessRunRequest, HarnessExecutionPlan]:
    schema = public / 'action.schema.json'
    schema.write_text('{}', encoding='utf-8')
    request = HarnessRunRequest(
        run_id='isolation-test-run',
        episode_id='isolation-test-episode',
        workspace=public.resolve(),
        prompt='Return one JSON object.',
        action_schema_path=schema.resolve(),
        submission_path=(public / 'submission.json').resolve(),
        requested_model='test-model',
    )
    plan = HarnessExecutionPlan(
        harness=HarnessKind.CODEX_CLI,
        argv=(
            '/host/bin/codex',
            'exec',
            '--output-schema',
            str(request.action_schema_path),
            '--output-last-message',
            str(request.submission_path),
            request.prompt,
        ),
        cwd=public.resolve(),
        requested_model=request.requested_model,
        submission_path=request.submission_path,
        trace_format='jsonl',
    )
    return request, plan


def test_plan_has_no_worker_default_route_dns_or_host_mount_escape(tmp_path: Path) -> None:
    public = (tmp_path / 'public').resolve()
    output = (tmp_path / 'output').resolve()
    public.mkdir()
    output.mkdir()
    docker = tmp_path / 'docker'
    docker.touch()
    request, harness_plan = _request_and_plan(public)
    contract = _contract(worker_environment_names=('OPENAI_API_KEY',))

    plan = build_docker_isolation_plan(
        contract=contract,
        harness_plan=harness_plan,
        request=request,
        docker_executable=docker,
        public_input=public,
        private_output=output,
        environment_names=('OPENAI_API_KEY',),
    )

    assert '--internal' in plan.network_create_argv
    assert '--ipv6=false' in plan.network_create_argv
    assert 'com.docker.network.bridge.gateway_mode_ipv4=isolated' in plan.network_create_argv
    assert '--dns=127.0.0.1' in plan.worker_create_argv
    assert f'modelbench-egress:{plan.broker_ipv4}' in plan.worker_create_argv
    assert (
        f'--mount=type=bind,src={public},dst=/input,readonly,bind-propagation=rprivate,bind-recursive=readonly'
    ) in plan.worker_create_argv
    assert f'--mount=type=bind,src={output},dst=/output,bind-propagation=rprivate' in plan.worker_create_argv
    assert '--read-only' in plan.worker_create_argv
    assert '--cap-drop=ALL' in plan.worker_create_argv
    assert '--security-opt=no-new-privileges=true' in plan.worker_create_argv
    assert '--security-opt=seccomp=builtin' in plan.worker_create_argv
    assert plan.worker_create_argv[plan.worker_create_argv.index('--entrypoint') + 1] == '/usr/bin/codex'
    assert '/host/bin/codex' not in plan.worker_create_argv
    assert '/input/action.schema.json' in plan.worker_create_argv
    assert '/output/submission.json' in plan.worker_create_argv
    assert 'OPENAI_API_KEY' in plan.worker_create_argv
    assert contract.contract_sha256 == plan.contract_sha256
    assert contract.official_score_eligible is False


def test_plan_preserves_executable_shim_symlink(tmp_path: Path) -> None:
    public = (tmp_path / 'public').resolve()
    output = (tmp_path / 'output').resolve()
    public.mkdir()
    output.mkdir()
    executable = tmp_path / 'mise'
    executable.touch()
    docker_shim = tmp_path / 'docker'
    docker_shim.symlink_to(executable)
    request, harness_plan = _request_and_plan(public)
    contract = _contract()

    executor = DockerIsolatedHarnessExecutor(contract, docker_executable=docker_shim)
    plan = build_docker_isolation_plan(
        contract=contract,
        harness_plan=harness_plan,
        request=request,
        docker_executable=docker_shim,
        public_input=public,
        private_output=output,
    )

    assert executor.docker_executable == docker_shim.absolute()
    assert plan.network_create_argv[0] == str(docker_shim.absolute())


@pytest.mark.parametrize(
    'name',
    ('HOME', 'HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'DOCKER_HOST'),
)
def test_caller_cannot_override_controller_environment(name: str, tmp_path: Path) -> None:
    public = (tmp_path / 'public').resolve()
    output = (tmp_path / 'output').resolve()
    public.mkdir()
    output.mkdir()
    docker = tmp_path / 'docker'
    docker.touch()
    request, harness_plan = _request_and_plan(public)

    with pytest.raises(ValueError, match='controller-reserved'):
        build_docker_isolation_plan(
            contract=_contract(),
            harness_plan=harness_plan,
            request=request,
            docker_executable=docker,
            public_input=public,
            private_output=output,
            environment_names=(name,),
        )


def test_untranslated_absolute_harness_argument_is_rejected(tmp_path: Path) -> None:
    public = (tmp_path / 'public').resolve()
    output = (tmp_path / 'output').resolve()
    public.mkdir()
    output.mkdir()
    docker = tmp_path / 'docker'
    docker.touch()
    request, harness_plan = _request_and_plan(public)
    escaped = harness_plan.model_copy(update={'argv': (*harness_plan.argv, '/host/private/secret')})

    with pytest.raises(ValueError, match='untranslated absolute host path'):
        build_docker_isolation_plan(
            contract=_contract(),
            harness_plan=escaped,
            request=request,
            docker_executable=docker,
            public_input=public,
            private_output=output,
        )


def test_contract_freezes_worker_environment_names(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match='must be sorted'):
        _contract(worker_environment_names=('Z_TOKEN', 'A_TOKEN'))

    with pytest.raises(ValueError, match='differ from the frozen'):
        DockerIsolatedHarnessExecutor(
            _contract(worker_environment_names=('OPENAI_API_KEY',)),
            docker_executable=tmp_path / 'docker',
            worker_environment={},
        )


@pytest.mark.parametrize(
    'host',
    ('*.openai.com', 'OpenAI.com', 'openai.com.', '127.0.0.1', 'evil_openai.com', 'localhost'),
)
def test_contract_rejects_broad_or_ambiguous_connect_hosts(host: str) -> None:
    with pytest.raises((ValidationError, ValueError)):
        _contract(allowed_connect_hosts=(host,))


def test_network_inspection_fails_closed_without_isolated_gateway_mode() -> None:
    with pytest.raises(RuntimeError, match='isolated'):
        assert_isolated_network_inspection(
            {
                'Internal': True,
                'EnableIPv6': False,
                'Options': {},
                'IPAM': {'Config': [{'Subnet': '10.90.0.0/29', 'Gateway': '10.90.0.1'}]},
            }
        )
    assert_isolated_network_inspection(
        {
            'Internal': True,
            'EnableIPv6': False,
            'Options': {'com.docker.network.bridge.gateway_mode_ipv4': 'isolated'},
            'IPAM': {'Config': [{'Subnet': '10.90.0.0/29'}]},
        }
    )


def test_prepare_mounts_rejects_symlinks_and_nonempty_output(tmp_path: Path) -> None:
    public = (tmp_path / 'public').resolve()
    output = (tmp_path / 'output').resolve()
    public.mkdir()
    output.mkdir()
    (public / 'TASK.md').write_text('task', encoding='utf-8')
    prepare_isolation_directories(public, output)
    (output / 'old.json').write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError, match='must be empty'):
        prepare_isolation_directories(public, output)
    (output / 'old.json').unlink()
    (public / 'escape').symlink_to(tmp_path)
    with pytest.raises(ValueError, match='symlinks'):
        prepare_isolation_directories(public, output)


@pytest.mark.parametrize('authority', ('api.openai.com:80', 'api.openai.com:8443', '1.1.1.1:443'))
def test_connect_broker_allows_only_exact_dns_host_on_443(authority: str) -> None:
    with pytest.raises(ValueError):
        parse_connect_authority(authority)
    assert normalize_exact_host('api.openai.com') == 'api.openai.com'
    assert parse_connect_authority('api.openai.com:443') == ('api.openai.com', 443)


def test_tls_client_hello_sni_parser_extracts_exact_host() -> None:
    host = b'api.openai.com'
    server_name = b'\x00' + len(host).to_bytes(2, 'big') + host
    server_name_list = len(server_name).to_bytes(2, 'big') + server_name
    extension = b'\x00\x00' + len(server_name_list).to_bytes(2, 'big') + server_name_list
    hello = (
        b'\x03\x03'
        + bytes(32)
        + b'\x00'
        + b'\x00\x02\x13\x01'
        + b'\x01\x00'
        + len(extension).to_bytes(2, 'big')
        + extension
    )
    assert parse_client_hello_sni(hello) == 'api.openai.com'


def test_resolver_rejects_private_or_mixed_dns_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple[object, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443)),
        ]

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    with pytest.raises(ValueError, match='non-global'):
        resolve_global_addresses('api.openai.com')


def test_real_docker_worker_can_read_input_write_output_and_not_modify_input(tmp_path: Path) -> None:
    del tmp_path
    docker = shutil.which('docker')
    if docker is None:
        pytest.skip('Docker CLI is unavailable')
    image = 'curlimages/curl:latest'
    inspect = subprocess.run(
        (docker, 'image', 'inspect', image, '--format', '{{.Id}}'),
        check=False,
        capture_output=True,
        text=True,
    )
    if inspect.returncode != 0:
        pytest.skip('local isolation probe image is unavailable')
    image_id = inspect.stdout.strip()
    if not image_id.startswith('sha256:'):
        pytest.skip('local isolation probe image has no immutable ID')

    # Colima shares the macOS user tree with its VM, but not pytest's /private
    # temporary root. Keep this probe inside the checked-out user workspace.
    probe_root = Path(tempfile.mkdtemp(prefix='.modelbench-isolation-test-', dir=Path.cwd())).resolve()
    public = probe_root / 'public'
    output = probe_root / 'output'
    public.mkdir()
    output.mkdir()
    (public / 'TASK.md').write_text('isolated-input\n', encoding='utf-8')
    (public / 'action.schema.json').write_text('{}', encoding='utf-8')
    prepare_isolation_directories(public, output)
    request = HarnessRunRequest(
        run_id='real-docker-isolation-test',
        episode_id='real-docker-isolation-test',
        workspace=public,
        prompt='probe',
        action_schema_path=public / 'action.schema.json',
        submission_path=public / 'submission.json',
        requested_model='probe',
    )
    command = (
        'cat /input/TASK.md > /output/submission.json; '
        'if printf bad >> /input/TASK.md 2>/dev/null; then exit 71; fi; '
        'if touch /root/escape 2>/dev/null; then exit 72; fi'
    )
    harness_plan = HarnessExecutionPlan(
        harness=HarnessKind.CODEX_CLI,
        argv=('/host/sh', '-c', command),
        cwd=public,
        requested_model='probe',
        submission_path=request.submission_path,
        trace_format='jsonl',
    )
    contract = _contract(
        worker_image=image_id,
        broker_image=image_id,
        container_executable='/bin/sh',
    )
    plan = build_docker_isolation_plan(
        contract=contract,
        harness_plan=harness_plan,
        request=request,
        docker_executable=Path(docker),
        public_input=public,
        private_output=output,
    )
    worker_name = f'mb-{plan.run_slug}-worker'
    try:
        subprocess.run(plan.network_create_argv, check=True, capture_output=True)
        network = subprocess.run(
            (docker, 'network', 'inspect', plan.network_name),
            check=True,
            capture_output=True,
            text=True,
        )
        assert_isolated_network_inspection(json.loads(network.stdout)[0])
        subprocess.run(plan.worker_create_argv, check=True, capture_output=True)
        completed = subprocess.run(
            (docker, 'start', '--attach', worker_name),
            check=False,
            capture_output=True,
            text=True,
        )
        assert completed.returncode == 0, completed.stderr
        assert (output / 'submission.json').read_text(encoding='utf-8') == 'isolated-input\n'
        assert (public / 'TASK.md').read_text(encoding='utf-8') == 'isolated-input\n'
    finally:
        subprocess.run((docker, 'rm', '--force', worker_name), check=False, capture_output=True)
        subprocess.run((docker, 'network', 'rm', plan.network_name), check=False, capture_output=True)
        shutil.rmtree(probe_root)


def test_real_executor_allows_exact_host_and_blocks_other_and_direct_egress() -> None:
    docker = shutil.which('docker')
    if docker is None:
        pytest.skip('Docker CLI is unavailable')

    def image_id(image: str) -> str:
        inspected = subprocess.run(
            (docker, 'image', 'inspect', image, '--format', '{{.Id}}'),
            check=False,
            capture_output=True,
            text=True,
        )
        return inspected.stdout.strip() if inspected.returncode == 0 else ''

    worker_image = image_id('curlimages/curl:latest')
    broker_image = image_id('simreplay-modelbench-egress:v0.1')
    if not worker_image.startswith('sha256:') or not broker_image.startswith('sha256:'):
        pytest.skip('local worker or ModelBench broker test image is unavailable')
    external_preflight = subprocess.run(
        (
            docker,
            'run',
            '--rm',
            '--pull=never',
            worker_image,
            '-fsS',
            '--max-time',
            '10',
            'https://example.com',
            '-o',
            '/dev/null',
        ),
        check=False,
        capture_output=True,
    )
    if external_preflight.returncode != 0:
        pytest.skip('Docker runtime has no external DNS/TLS connectivity for the egress integration test')

    probe_root = Path(tempfile.mkdtemp(prefix='.modelbench-executor-test-', dir=Path.cwd())).resolve()
    public = probe_root / 'public'
    public.mkdir()
    (public / 'TASK.md').write_text('executor-input\n', encoding='utf-8')
    (public / 'action.schema.json').write_text('{}', encoding='utf-8')
    request = HarnessRunRequest(
        run_id='real-docker-executor-test',
        episode_id='real-docker-executor-test',
        workspace=public,
        prompt='probe',
        action_schema_path=public / 'action.schema.json',
        submission_path=public / 'submission.json',
        requested_model='probe',
    )
    command = (
        'cat /input/TASK.md > /output/submission.json; '
        'curl -fsS --max-time 10 https://example.com -o /output/allowed.html || exit 80; '
        'if curl -fsS --max-time 5 https://iana.org -o /dev/null; then exit 81; fi; '
        'if curl --noproxy "*" -kfsS --max-time 5 https://1.1.1.1 -o /dev/null; then exit 82; fi'
    )
    harness_plan = HarnessExecutionPlan(
        harness=HarnessKind.CODEX_CLI,
        argv=('/host/sh', '-c', command),
        cwd=public,
        requested_model='probe',
        submission_path=request.submission_path,
        trace_format='jsonl',
    )
    contract = _contract(
        worker_image=worker_image,
        broker_image=broker_image,
        container_executable='/bin/sh',
        allowed_connect_hosts=('example.com',),
    )
    executor = DockerIsolatedHarnessExecutor(contract, docker_executable=Path(docker))
    try:
        result = executor(harness_plan, request)
        assert result.exit_code == 0, result.stderr
        assert result.submission_text == 'executor-input\n'
        assert (probe_root / 'harness-output' / 'allowed.html').stat().st_size > 0
        assert executor.last_receipt is not None
        assert executor.last_receipt.run_id == request.run_id
        assert executor.last_receipt.episode_id == request.episode_id
        assert executor.last_receipt.filesystem_policy_enforced is True
        assert executor.last_receipt.egress_topology_enforced is True
        assert executor.last_receipt.official_score_eligible is False
    finally:
        shutil.rmtree(probe_root)
