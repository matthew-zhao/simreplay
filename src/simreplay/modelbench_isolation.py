"""Fail-closed Docker isolation contracts and plans for ModelBench workers.

The controller can review and hash the exact worker boundary without starting a
paid model call, then apply the same plan through a fail-closed executor. The
worker is connected only to an internal bridge in Docker's ``isolated`` gateway
mode; a separately controlled, dual-homed CONNECT broker is its sole egress path.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import stat
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self, cast

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.engine import ProcessResult, deterministic_environment, run_process
from simreplay.modelbench_harness import HarnessExecutionPlan, HarnessProcessOutput, HarnessRunRequest
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_ISOLATION_VERSION = 'simreplay.modelbench-isolation.v0.1'
_CONTAINER_INPUT = Path('/input')
_CONTAINER_OUTPUT = Path('/output')
_CONTAINER_HOME = Path('/home/modelbench')
_BROKER_HOSTNAME = 'modelbench-egress'


class DockerIsolationContract(StrictModel):
    """Frozen security policy for one kind of ModelBench worker."""

    schema_version: Literal['simreplay.modelbench-isolation.v0.1'] = MODELBENCH_ISOLATION_VERSION
    worker_image: str = Field(pattern=r'^sha256:[0-9a-f]{64}$')
    broker_image: str = Field(pattern=r'^sha256:[0-9a-f]{64}$')
    container_executable: str = Field(pattern=r'^/[^\x00]+$')
    allowed_connect_hosts: tuple[str, ...] = Field(min_length=1)
    worker_environment_names: tuple[str, ...] = ()
    allowed_connect_port: Literal[443] = 443
    root_filesystem_read_only: Literal[True] = True
    public_input_read_only: Literal[True] = True
    dedicated_output_mount: Literal[True] = True
    clean_home_tmpfs: Literal[True] = True
    cap_drop_all: Literal[True] = True
    no_new_privileges: Literal[True] = True
    seccomp_profile: Literal['builtin'] = 'builtin'
    internal_network: Literal[True] = True
    gateway_mode_ipv4: Literal['isolated'] = 'isolated'
    external_dns_enabled_for_worker: Literal[False] = False
    broker_addressed_without_dns: Literal[True] = True
    worker_user: str = Field(
        default_factory=lambda: f'{os.geteuid()}:{os.getegid()}',
        pattern=r'^[1-9][0-9]*:[1-9][0-9]*$',
    )
    pids_limit: int = Field(default=256, ge=16, le=4096)
    memory: str = Field(default='4g', pattern=r'^[1-9][0-9]*(?:m|g)$')
    cpus: float = Field(default=2.0, gt=0.0, le=64.0, allow_inf_nan=False)
    tmpfs_size: str = Field(default='512m', pattern=r'^[1-9][0-9]*(?:m|g)$')
    home_tmpfs_size: str = Field(default='512m', pattern=r'^[1-9][0-9]*(?:m|g)$')
    credential_boundary: Literal['worker_visible_credentials'] = 'worker_visible_credentials'
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_exact_hosts(self) -> Self:
        normalized = tuple(_normalize_exact_host(host) for host in self.allowed_connect_hosts)
        if normalized != self.allowed_connect_hosts:
            raise ValueError('CONNECT hosts must already be lowercase canonical DNS names')
        if len(normalized) != len(set(normalized)):
            raise ValueError('CONNECT hosts must be unique')
        _validate_environment_names(self.worker_environment_names)
        if self.worker_environment_names != tuple(sorted(self.worker_environment_names)):
            raise ValueError('worker environment variable names must be sorted')
        expected_user = f'{os.geteuid()}:{os.getegid()}'
        if self.worker_user != expected_user:
            raise ValueError('bind-mounted workers must use the controller numeric uid:gid')
        uid, gid = (int(item) for item in self.worker_user.split(':', 1))
        if uid == 0 or gid == 0:
            raise ValueError('ModelBench isolation requires a non-root controller uid and gid')
        return self

    @property
    def contract_sha256(self) -> str:
        return sha256_json(self)


class DockerIsolationPlan(StrictModel):
    """Shell-free Docker commands and paths reviewed before execution."""

    schema_version: Literal['simreplay.modelbench-isolation-plan.v0.1'] = 'simreplay.modelbench-isolation-plan.v0.1'
    contract_sha256: str = Field(pattern=SHA256_PATTERN)
    run_slug: str = Field(pattern=r'^[a-z0-9][a-z0-9-]{0,62}$')
    network_name: str = Field(pattern=r'^[a-z0-9][a-z0-9_.-]+$')
    broker_egress_network_name: str = Field(pattern=r'^[a-z0-9][a-z0-9_.-]+$')
    network_subnet: str
    broker_ipv4: str
    worker_ipv4: str
    public_input: Path
    private_output: Path
    network_create_argv: tuple[str, ...]
    broker_egress_network_create_argv: tuple[str, ...]
    broker_create_argv: tuple[str, ...]
    broker_connect_worker_network_argv: tuple[str, ...]
    worker_create_argv: tuple[str, ...]

    @model_validator(mode='after')
    def validate_boundary(self) -> Self:
        subnet = ipaddress.ip_network(self.network_subnet, strict=True)
        if subnet.version != 4 or subnet.prefixlen != 29:
            raise ValueError('worker isolation network must be one private IPv4 /29')
        if not subnet.is_private:
            raise ValueError('worker isolation subnet must be private')
        if ipaddress.ip_address(self.broker_ipv4) not in subnet:
            raise ValueError('broker address must be inside the worker network')
        if ipaddress.ip_address(self.worker_ipv4) not in subnet:
            raise ValueError('worker address must be inside the worker network')
        if self.broker_ipv4 == self.worker_ipv4:
            raise ValueError('broker and worker addresses must differ')
        if not self.public_input.is_absolute() or not self.private_output.is_absolute():
            raise ValueError('isolation mount sources must be absolute')
        return self


class DockerIsolationProbe(StrictModel):
    """Controller-observed facts required before an isolated run is accepted."""

    schema_version: Literal['simreplay.modelbench-isolation-probe.v0.1'] = 'simreplay.modelbench-isolation-probe.v0.1'
    contract_sha256: str = Field(pattern=SHA256_PATTERN)
    docker_server_version: str = Field(min_length=1)
    docker_server_os: Literal['linux']
    security_options: tuple[str, ...]
    network_internal: Literal[True]
    gateway_mode_ipv4: Literal['isolated']
    network_has_gateway: Literal[False]
    worker_has_default_route: Literal[False]
    worker_external_dns_blocked: Literal[True]
    worker_direct_ipv4_egress_blocked: Literal[True]
    worker_rootfs_read_only: Literal[True]
    worker_capabilities_empty: Literal[True]
    worker_no_new_privileges: Literal[True]
    worker_seccomp_enforcing: Literal[True]
    worker_host_sentinel_unreadable: Literal[True]
    worker_input_write_blocked: Literal[True]
    worker_output_write_succeeded: Literal[True]

    @model_validator(mode='after')
    def validate_security_options(self) -> Self:
        required = {'name=apparmor', 'name=seccomp,profile=builtin'}
        if not required.issubset(set(self.security_options)):
            raise ValueError('Docker server must report AppArmor and builtin seccomp')
        return self

    @property
    def probe_sha256(self) -> str:
        return sha256_json(self)


class DockerIsolationExecutionReceipt(StrictModel):
    """Controller-held record of the boundary actually applied to one worker."""

    schema_version: Literal['simreplay.modelbench-isolation-receipt.v0.1'] = (
        'simreplay.modelbench-isolation-receipt.v0.1'
    )
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    harness_request_sha256: str = Field(pattern=SHA256_PATTERN)
    harness_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    contract_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    docker_server_version: str = Field(min_length=1)
    docker_security_options: tuple[str, ...]
    worker_image: str = Field(pattern=r'^sha256:[0-9a-f]{64}$')
    broker_image: str = Field(pattern=r'^sha256:[0-9a-f]{64}$')
    network_inspection_sha256: str = Field(pattern=SHA256_PATTERN)
    worker_inspection_sha256: str = Field(pattern=SHA256_PATTERN)
    broker_inspection_sha256: str = Field(pattern=SHA256_PATTERN)
    broker_log_sha256: str = Field(pattern=SHA256_PATTERN)
    started_at: datetime
    finished_at: datetime
    worker_exit_code: int | None
    worker_timed_out: bool
    worker_output_overflow: bool
    filesystem_policy_enforced: Literal[True]
    egress_topology_enforced: Literal[True]
    cleanup_succeeded: Literal[True]
    credentials_visible_to_worker: Literal[True]
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_times(self) -> Self:
        if self.started_at.tzinfo is None or self.finished_at.tzinfo is None:
            raise ValueError('isolation receipt timestamps must be timezone-aware')
        if self.finished_at < self.started_at:
            raise ValueError('isolation receipt cannot finish before it starts')
        return self

    @property
    def receipt_sha256(self) -> str:
        return sha256_json(self)


class DockerIsolatedHarnessExecutor:
    """Execute a harness inside the reviewed Docker boundary.

    This strengthens transparent local evaluation but deliberately does not
    claim official eligibility: credentials supplied for provider transport are
    still visible inside the worker.  ``last_receipt`` is controller-held and is
    populated only after successful teardown of every created Docker resource.
    """

    def __init__(
        self,
        contract: DockerIsolationContract,
        *,
        docker_executable: Path,
        worker_environment: Mapping[str, str] | None = None,
    ) -> None:
        self.contract = contract
        self.docker_executable = docker_executable.absolute()
        self.worker_environment = dict(worker_environment or {})
        _validate_environment_names(tuple(self.worker_environment))
        if tuple(sorted(self.worker_environment)) != self.contract.worker_environment_names:
            raise ValueError('active worker environment names differ from the frozen isolation contract')
        self.last_receipt: DockerIsolationExecutionReceipt | None = None

    def __call__(
        self,
        plan: HarnessExecutionPlan,
        request: HarnessRunRequest,
    ) -> HarnessProcessOutput:
        if self.last_receipt is not None:
            raise RuntimeError('one Docker isolated executor instance may run only once')
        output = request.workspace.parent / 'harness-output'
        output.mkdir(mode=0o700, exist_ok=False)
        prepare_isolation_directories(request.workspace, output)
        isolation_plan = build_docker_isolation_plan(
            contract=self.contract,
            harness_plan=plan,
            request=request,
            docker_executable=self.docker_executable,
            public_input=request.workspace,
            private_output=output,
            environment_names=tuple(self.worker_environment),
        )
        docker_environment = deterministic_environment(self.worker_environment)
        started_at = datetime.now(UTC)
        worker_name = f'mb-{isolation_plan.run_slug}-worker'
        broker_name = f'mb-{isolation_plan.run_slug}-egress'
        created_worker = False
        created_broker = False
        created_worker_network = False
        created_egress_network = False
        cleanup_succeeded = True
        worker_result: ProcessResult | None = None
        network_inspection: Mapping[str, object] | None = None
        worker_inspection: Mapping[str, object] | None = None
        broker_inspection: Mapping[str, object] | None = None
        broker_log = b''

        server, security_options = _probe_docker_server(self.docker_executable, docker_environment)
        _assert_image(self.docker_executable, self.contract.worker_image, docker_environment)
        _assert_image(self.docker_executable, self.contract.broker_image, docker_environment)
        try:
            _docker_required(isolation_plan.network_create_argv, docker_environment)
            created_worker_network = True
            _docker_required(isolation_plan.broker_egress_network_create_argv, docker_environment)
            created_egress_network = True
            network_inspection = _docker_inspect_network(
                self.docker_executable,
                isolation_plan.network_name,
                docker_environment,
            )
            assert_isolated_network_inspection(network_inspection)

            _docker_required(isolation_plan.broker_create_argv, docker_environment)
            created_broker = True
            _docker_required(isolation_plan.broker_connect_worker_network_argv, docker_environment)
            _docker_required((str(self.docker_executable), 'start', broker_name), docker_environment)
            _wait_for_broker(self.docker_executable, broker_name, docker_environment)
            broker_inspection = _docker_inspect_container(
                self.docker_executable,
                broker_name,
                docker_environment,
            )
            _assert_broker_inspection(broker_inspection, isolation_plan, self.contract)

            _docker_required(isolation_plan.worker_create_argv, docker_environment)
            created_worker = True
            worker_inspection = _docker_inspect_container(
                self.docker_executable,
                worker_name,
                docker_environment,
            )
            _assert_worker_inspection(worker_inspection, isolation_plan, self.contract)
            worker_result = run_process(
                (str(self.docker_executable), 'start', '--attach', worker_name),
                cwd=request.workspace,
                timeout_seconds=request.timeout_seconds,
                environment=docker_environment,
                maximum_output_bytes=request.maximum_output_bytes,
            )
            broker_log = _docker_optional(
                (str(self.docker_executable), 'logs', broker_name),
                docker_environment,
                maximum_output_bytes=4 * 1024 * 1024,
            ).stderr
        finally:
            cleanup_commands: list[tuple[str, ...]] = []
            if created_worker:
                cleanup_commands.append((str(self.docker_executable), 'rm', '--force', worker_name))
            if created_broker:
                cleanup_commands.append((str(self.docker_executable), 'rm', '--force', broker_name))
            if created_worker_network:
                cleanup_commands.append((str(self.docker_executable), 'network', 'rm', isolation_plan.network_name))
            if created_egress_network:
                cleanup_commands.append(
                    (str(self.docker_executable), 'network', 'rm', isolation_plan.broker_egress_network_name)
                )
            for command in cleanup_commands:
                cleanup = _docker_optional(command, docker_environment)
                cleanup_succeeded = cleanup_succeeded and cleanup.exit_code == 0

        if not cleanup_succeeded:
            raise RuntimeError('Docker isolation resource cleanup failed')
        if (
            worker_result is None
            or network_inspection is None
            or worker_inspection is None
            or broker_inspection is None
        ):
            raise RuntimeError('Docker isolation lifecycle did not reach worker execution')
        submission = _read_isolated_submission(output / request.submission_path.name, request.maximum_output_bytes)
        receipt = DockerIsolationExecutionReceipt(
            run_id=request.run_id,
            episode_id=request.episode_id,
            harness_request_sha256=sha256_json(request),
            harness_plan_sha256=sha256_json(plan),
            contract_sha256=self.contract.contract_sha256,
            plan_sha256=sha256_json(isolation_plan),
            docker_server_version=str(server['Version']),
            docker_security_options=security_options,
            worker_image=self.contract.worker_image,
            broker_image=self.contract.broker_image,
            network_inspection_sha256=sha256_json(network_inspection),
            worker_inspection_sha256=sha256_json(_redact_container_environment(worker_inspection)),
            broker_inspection_sha256=sha256_json(_redact_container_environment(broker_inspection)),
            broker_log_sha256=hashlib.sha256(broker_log).hexdigest(),
            started_at=started_at,
            finished_at=datetime.now(UTC),
            worker_exit_code=worker_result.exit_code,
            worker_timed_out=worker_result.timed_out,
            worker_output_overflow=worker_result.output_overflow,
            filesystem_policy_enforced=True,
            egress_topology_enforced=True,
            cleanup_succeeded=True,
            credentials_visible_to_worker=True,
        )
        self.last_receipt = receipt
        return HarnessProcessOutput(
            exit_code=worker_result.exit_code,
            stdout=worker_result.stdout.decode('utf-8', errors='replace'),
            stderr=worker_result.stderr.decode('utf-8', errors='replace'),
            timed_out=worker_result.timed_out,
            output_overflow=worker_result.output_overflow,
            submission_text=submission,
        )


def build_docker_isolation_plan(
    *,
    contract: DockerIsolationContract,
    harness_plan: HarnessExecutionPlan,
    request: HarnessRunRequest,
    docker_executable: Path,
    public_input: Path,
    private_output: Path,
    environment_names: Sequence[str] = (),
) -> DockerIsolationPlan:
    """Build exact fail-closed Docker commands without executing them.

    Secret values are intentionally absent from the command line.  Names in
    ``environment_names`` are passed as ``--env NAME`` and must be supplied only
    to the trusted Docker client process at execution time.
    """

    docker = docker_executable.absolute()
    public = public_input.resolve()
    output = private_output.resolve()
    if not docker.is_absolute() or not public.is_absolute() or not output.is_absolute():
        raise ValueError('Docker executable and mount paths must be absolute')
    if public == output or public in output.parents or output in public.parents:
        raise ValueError('public input and private output mounts must be disjoint')
    if request.workspace.resolve() != public or harness_plan.cwd.resolve() != public:
        raise ValueError('harness plan must be rooted at the exact public input directory')
    _validate_environment_names(environment_names)
    if tuple(sorted(environment_names)) != contract.worker_environment_names:
        raise ValueError('planned worker environment names differ from the frozen isolation contract')

    run_slug = _run_slug(request.run_id)
    subnet = _deterministic_subnet(request.run_id)
    broker_ip = str(subnet.network_address + 2)
    worker_ip = str(subnet.network_address + 3)
    network_name = f'mb-{run_slug}-isolated'
    egress_network_name = f'mb-{run_slug}-broker-egress'

    network_create = (
        str(docker),
        'network',
        'create',
        '--driver=bridge',
        '--internal',
        '--ipv6=false',
        '--subnet',
        str(subnet),
        '--opt',
        'com.docker.network.bridge.gateway_mode_ipv4=isolated',
        network_name,
    )
    egress_network_create = (
        str(docker),
        'network',
        'create',
        '--driver=bridge',
        egress_network_name,
    )
    allowed_hosts = ','.join(contract.allowed_connect_hosts)
    broker_create = (
        str(docker),
        'create',
        '--name',
        f'mb-{run_slug}-egress',
        '--network',
        egress_network_name,
        '--read-only',
        '--cap-drop=ALL',
        '--security-opt=no-new-privileges=true',
        '--security-opt=seccomp=builtin',
        '--pids-limit=128',
        '--memory=256m',
        '--cpus=0.5',
        '--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m',
        '--env',
        f'MODELBENCH_ALLOWED_CONNECT_HOSTS={allowed_hosts}',
        '--env',
        'MODELBENCH_PROXY_PORT=8080',
        '--pull=never',
        contract.broker_image,
    )
    broker_connect_worker_network = (
        str(docker),
        'network',
        'connect',
        '--ip',
        broker_ip,
        network_name,
        f'mb-{run_slug}-egress',
    )

    translated = _translate_harness_argv(contract, harness_plan, request)
    worker_create: list[str] = [
        str(docker),
        'create',
        '--name',
        f'mb-{run_slug}-worker',
        '--network',
        network_name,
        '--ip',
        worker_ip,
        '--dns=127.0.0.1',
        '--add-host',
        f'{_BROKER_HOSTNAME}:{broker_ip}',
        '--read-only',
        '--cap-drop=ALL',
        '--security-opt=no-new-privileges=true',
        '--security-opt=seccomp=builtin',
        f'--pids-limit={contract.pids_limit}',
        f'--memory={contract.memory}',
        f'--cpus={contract.cpus:g}',
        '--ulimit=core=0:0',
        '--ulimit=nofile=1024:1024',
        '--ipc=none',
        f'--user={contract.worker_user}',
        f'--workdir={_CONTAINER_INPUT}',
        (
            f'--mount=type=bind,src={public},dst={_CONTAINER_INPUT},'
            'readonly,bind-propagation=rprivate,bind-recursive=readonly'
        ),
        f'--mount=type=bind,src={output},dst={_CONTAINER_OUTPUT},bind-propagation=rprivate',
        f'--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={contract.tmpfs_size}',
        _home_tmpfs_argument(contract),
        '--env',
        f'HOME={_CONTAINER_HOME}',
        '--env',
        'LANG=C.UTF-8',
        '--env',
        'LC_ALL=C.UTF-8',
        '--env',
        'TZ=UTC',
        '--env',
        f'HTTP_PROXY=http://{_BROKER_HOSTNAME}:8080',
        '--env',
        f'HTTPS_PROXY=http://{_BROKER_HOSTNAME}:8080',
        '--env',
        f'http_proxy=http://{_BROKER_HOSTNAME}:8080',
        '--env',
        f'https_proxy=http://{_BROKER_HOSTNAME}:8080',
        '--env',
        'NO_PROXY=',
        '--env',
        'no_proxy=',
    ]
    for name in sorted(environment_names):
        worker_create.extend(('--env', name))
    worker_create.extend(
        (
            '--entrypoint',
            contract.container_executable,
            '--pull=never',
            contract.worker_image,
            *translated,
        )
    )

    return DockerIsolationPlan(
        contract_sha256=contract.contract_sha256,
        run_slug=run_slug,
        network_name=network_name,
        broker_egress_network_name=egress_network_name,
        network_subnet=str(subnet),
        broker_ipv4=broker_ip,
        worker_ipv4=worker_ip,
        public_input=public,
        private_output=output,
        network_create_argv=network_create,
        broker_egress_network_create_argv=egress_network_create,
        broker_create_argv=broker_create,
        broker_connect_worker_network_argv=broker_connect_worker_network,
        worker_create_argv=tuple(worker_create),
    )


def assert_isolated_network_inspection(network: Mapping[str, object]) -> None:
    """Fail closed unless Docker reports the host-inaccessible network shape."""

    if network.get('Internal') is not True:
        raise RuntimeError('Docker worker network is not internal')
    if network.get('EnableIPv6') is not False:
        raise RuntimeError('Docker worker network unexpectedly enables IPv6')
    options = network.get('Options')
    if not isinstance(options, dict) or options.get('com.docker.network.bridge.gateway_mode_ipv4') != 'isolated':
        raise RuntimeError('Docker Engine did not preserve isolated IPv4 gateway mode')
    ipam = network.get('IPAM')
    configurations = ipam.get('Config') if isinstance(ipam, dict) else None
    if not isinstance(configurations, list) or len(configurations) != 1:
        raise RuntimeError('Docker worker network has an unexpected IPAM configuration')
    configuration = configurations[0]
    if not isinstance(configuration, dict) or configuration.get('Gateway'):
        raise RuntimeError('Docker worker network unexpectedly exposes a host gateway')


def prepare_isolation_directories(public_input: Path, private_output: Path) -> None:
    """Validate controller-owned mount roots before Docker sees them."""

    public = public_input
    output = private_output
    for path, label in ((public, 'public input'), (output, 'private output')):
        if not path.is_absolute() or path.is_symlink():
            raise ValueError(f'{label} must be an absolute non-symlink directory')
        metadata = path.lstat()
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError(f'{label} must be a directory')
        if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
            raise PermissionError(f'{label} must be owned by the controller user')
    for descendant in public.rglob('*'):
        if descendant.is_symlink():
            raise ValueError('public input cannot contain symlinks')
        if not descendant.is_file():
            raise ValueError('public input can contain regular files only')
    if any(output.iterdir()):
        raise ValueError('private output must be empty before worker start')
    os.chmod(public, 0o700)
    os.chmod(output, 0o700)


def _translate_harness_argv(
    contract: DockerIsolationContract,
    plan: HarnessExecutionPlan,
    request: HarnessRunRequest,
) -> tuple[str, ...]:
    replacements = {
        str(plan.cwd): str(_CONTAINER_INPUT),
        str(request.workspace): str(_CONTAINER_INPUT),
        str(request.action_schema_path): str(_CONTAINER_INPUT / request.action_schema_path.name),
        str(request.submission_path): str(_CONTAINER_OUTPUT / request.submission_path.name),
    }
    translated: list[str] = []
    for argument in plan.argv[1:]:
        translated_argument = replacements.get(argument, argument)
        if translated_argument == argument and argument.startswith('/'):
            raise ValueError(f'untranslated absolute host path in harness argument: {argument}')
        translated.append(translated_argument)
    return tuple(translated)


def _home_tmpfs_argument(contract: DockerIsolationContract) -> str:
    uid, gid = contract.worker_user.split(':', 1)
    return (
        f'--tmpfs={_CONTAINER_HOME}:rw,noexec,nosuid,nodev,size={contract.home_tmpfs_size},'
        f'uid={uid},gid={gid},mode=0700'
    )


def _normalize_exact_host(host: str) -> str:
    if not host or host != host.strip() or host.endswith('.') or '*' in host:
        raise ValueError('CONNECT allowlist accepts exact DNS names only')
    try:
        ascii_host = host.encode('ascii').decode('ascii')
    except UnicodeError as error:
        raise ValueError('CONNECT hosts must be ASCII DNS names') from error
    if ascii_host.lower() != ascii_host:
        raise ValueError('CONNECT hosts must be lowercase')
    labels = ascii_host.split('.')
    if len(labels) < 2 or any(
        not label
        or len(label) > 63
        or label.startswith('-')
        or label.endswith('-')
        or any(not (character.isalnum() or character == '-') for character in label)
        for label in labels
    ):
        raise ValueError('CONNECT hosts must be canonical DNS names')
    try:
        ipaddress.ip_address(ascii_host)
    except ValueError:
        return ascii_host
    raise ValueError('CONNECT allowlist cannot contain IP literals')


def _validate_environment_names(names: Sequence[str]) -> None:
    if len(names) != len(set(names)):
        raise ValueError('worker environment names must be unique')
    for name in names:
        if not name or not (name[0].isalpha() or name[0] == '_'):
            raise ValueError('invalid worker environment variable name')
        if any(not (character.isalnum() or character == '_') for character in name):
            raise ValueError('invalid worker environment variable name')
        if name.upper() in {
            'ALL_PROXY',
            'DOCKER_CONFIG',
            'DOCKER_CONTEXT',
            'DOCKER_HOST',
            'HOME',
            'HTTP_PROXY',
            'HTTPS_PROXY',
            'NO_PROXY',
        }:
            raise ValueError(f'worker environment variable is controller-reserved: {name}')


def _run_slug(run_id: str) -> str:
    digest = hashlib.sha256(run_id.encode('utf-8')).hexdigest()[:12]
    prefix = ''.join(character if character.isalnum() else '-' for character in run_id.lower()).strip('-')
    prefix = prefix[:40].strip('-') or 'run'
    return f'{prefix}-{digest}'


def _deterministic_subnet(run_id: str) -> ipaddress.IPv4Network:
    """Return a per-run candidate /29; execution must reject overlap, not retry silently."""

    digest = hashlib.sha256(b'simreplay.modelbench-network.v1\0' + run_id.encode('utf-8')).digest()
    second = 64 + digest[0] % 64
    third = digest[1]
    fourth = (digest[2] % 32) * 8
    return ipaddress.IPv4Network(f'10.{second}.{third}.{fourth}/29', strict=True)


def _probe_docker_server(
    docker: Path,
    environment: Mapping[str, str],
) -> tuple[Mapping[str, object], tuple[str, ...]]:
    server = _docker_json(
        (str(docker), 'version', '--format', '{{json .Server}}'),
        environment,
    )
    if server.get('Os') != 'linux' or not isinstance(server.get('Version'), str):
        raise RuntimeError('ModelBench isolation requires a Linux Docker server')
    security_payload = _docker_json_value(
        (str(docker), 'info', '--format', '{{json .SecurityOptions}}'),
        environment,
    )
    if not isinstance(security_payload, list) or any(not isinstance(item, str) for item in security_payload):
        raise RuntimeError('Docker returned invalid security options')
    security_options = tuple(cast(list[str], security_payload))
    required = {'name=apparmor', 'name=seccomp,profile=builtin'}
    if not required.issubset(set(security_options)):
        raise RuntimeError('ModelBench isolation requires enforcing AppArmor and builtin seccomp')
    return server, security_options


def _assert_image(docker: Path, image: str, environment: Mapping[str, str]) -> None:
    inspected = _docker_json_value(
        (str(docker), 'image', 'inspect', image),
        environment,
    )
    if not isinstance(inspected, list) or len(inspected) != 1 or not isinstance(inspected[0], dict):
        raise RuntimeError(f'Docker image is unavailable by immutable ID: {image}')
    if inspected[0].get('Id') != image:
        raise RuntimeError('Docker image inspection did not reproduce the frozen image ID')


def _docker_inspect_network(
    docker: Path,
    network_name: str,
    environment: Mapping[str, str],
) -> Mapping[str, object]:
    inspected = _docker_json_value(
        (str(docker), 'network', 'inspect', network_name),
        environment,
    )
    if not isinstance(inspected, list) or len(inspected) != 1 or not isinstance(inspected[0], dict):
        raise RuntimeError('Docker returned an invalid network inspection')
    return cast(Mapping[str, object], inspected[0])


def _docker_inspect_container(
    docker: Path,
    container_name: str,
    environment: Mapping[str, str],
) -> Mapping[str, object]:
    inspected = _docker_json_value(
        (str(docker), 'inspect', container_name),
        environment,
    )
    if not isinstance(inspected, list) or len(inspected) != 1 or not isinstance(inspected[0], dict):
        raise RuntimeError('Docker returned an invalid container inspection')
    return cast(Mapping[str, object], inspected[0])


def _docker_json(argv: Sequence[str], environment: Mapping[str, str]) -> Mapping[str, object]:
    decoded = _docker_json_value(argv, environment)
    if not isinstance(decoded, dict):
        raise RuntimeError('Docker returned an invalid JSON object')
    return cast(Mapping[str, object], decoded)


def _docker_json_value(argv: Sequence[str], environment: Mapping[str, str]) -> object:
    result = _docker_required(argv, environment, maximum_output_bytes=16 * 1024 * 1024)
    try:
        return json.loads(result.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError('Docker returned malformed JSON') from error


def _docker_required(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    maximum_output_bytes: int = 4 * 1024 * 1024,
) -> ProcessResult:
    result = _docker_optional(argv, environment, maximum_output_bytes=maximum_output_bytes)
    if result.exit_code != 0 or result.timed_out or result.output_overflow:
        detail = (result.stderr or result.stdout).decode('utf-8', errors='replace')
        detail = ' '.join(detail.split())[-1_000:]
        raise RuntimeError(f'Docker isolation command failed: {detail or tuple(argv)}')
    return result


def _docker_optional(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    maximum_output_bytes: int = 4 * 1024 * 1024,
) -> ProcessResult:
    return run_process(
        tuple(argv),
        cwd=Path.cwd(),
        timeout_seconds=30.0,
        environment=environment,
        maximum_output_bytes=maximum_output_bytes,
    )


def _wait_for_broker(docker: Path, broker_name: str, environment: Mapping[str, str]) -> None:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        logs = _docker_optional(
            (str(docker), 'logs', broker_name),
            environment,
            maximum_output_bytes=1024 * 1024,
        )
        payload = logs.stdout + logs.stderr
        if b'START CONNECT' in payload:
            return
        state = _docker_json(
            (str(docker), 'inspect', '--format', '{{json .State}}', broker_name),
            environment,
        )
        if state.get('Running') is False:
            raise RuntimeError('ModelBench CONNECT broker exited before readiness')
        time.sleep(0.05)
    raise RuntimeError('ModelBench CONNECT broker did not become ready')


def _assert_broker_inspection(
    inspection: Mapping[str, object],
    plan: DockerIsolationPlan,
    contract: DockerIsolationContract,
) -> None:
    if inspection.get('Image') != contract.broker_image:
        raise RuntimeError('broker container image differs from the isolation contract')
    host = inspection.get('HostConfig')
    config = inspection.get('Config')
    networks = _inspection_networks(inspection)
    if not isinstance(host, dict) or not isinstance(config, dict):
        raise RuntimeError('broker inspection omitted host or image configuration')
    if host.get('ReadonlyRootfs') is not True:
        raise RuntimeError('broker root filesystem is not read-only')
    if _inspection_string_set(host.get('CapDrop'), 'broker CapDrop') != {'ALL'}:
        raise RuntimeError('broker did not drop all Linux capabilities')
    security_options = _inspection_string_set(host.get('SecurityOpt'), 'broker SecurityOpt')
    if not {'no-new-privileges=true', 'seccomp=builtin'}.issubset(security_options):
        raise RuntimeError('broker security options differ from the isolation contract')
    if not str(config.get('User') or '').split(':', 1)[0].isdigit() or str(config.get('User')).startswith('0'):
        raise RuntimeError('broker must run as a non-root numeric user')
    expected_networks = {plan.network_name, plan.broker_egress_network_name}
    if set(networks) != expected_networks:
        raise RuntimeError('broker must be attached to exactly the worker and egress networks')
    worker_network = networks[plan.network_name]
    if (
        not isinstance(worker_network, dict)
        or _configured_network_address(cast(Mapping[str, object], worker_network)) != plan.broker_ipv4
    ):
        raise RuntimeError('broker worker-network address differs from the frozen plan')


def _assert_worker_inspection(
    inspection: Mapping[str, object],
    plan: DockerIsolationPlan,
    contract: DockerIsolationContract,
) -> None:
    if inspection.get('Image') != contract.worker_image:
        raise RuntimeError('worker container image differs from the isolation contract')
    host = inspection.get('HostConfig')
    config = inspection.get('Config')
    mounts = inspection.get('Mounts')
    networks = _inspection_networks(inspection)
    if not isinstance(host, dict) or not isinstance(config, dict) or not isinstance(mounts, list):
        raise RuntimeError('worker inspection omitted security configuration')
    if config.get('User') != contract.worker_user:
        raise RuntimeError('worker numeric user differs from the isolation contract')
    if host.get('ReadonlyRootfs') is not True or _inspection_string_set(host.get('CapDrop'), 'worker CapDrop') != {
        'ALL'
    }:
        raise RuntimeError('worker root filesystem or capability policy is not enforced')
    security_options = _inspection_string_set(host.get('SecurityOpt'), 'worker SecurityOpt')
    if not {'no-new-privileges=true', 'seccomp=builtin'}.issubset(security_options):
        raise RuntimeError('worker security options differ from the isolation contract')
    if host.get('NetworkMode') != plan.network_name:
        raise RuntimeError('worker primary network differs from the isolated network')
    if host.get('Dns') != ['127.0.0.1']:
        raise RuntimeError('worker external DNS is not disabled')
    extra_hosts = _inspection_string_set(host.get('ExtraHosts'), 'worker ExtraHosts')
    if f'{_BROKER_HOSTNAME}:{plan.broker_ipv4}' not in extra_hosts:
        raise RuntimeError('worker broker address is not fixed in /etc/hosts')
    if set(networks) != {plan.network_name}:
        raise RuntimeError('worker is attached to a network other than its isolated bridge')
    worker_network = networks[plan.network_name]
    if (
        not isinstance(worker_network, dict)
        or _configured_network_address(cast(Mapping[str, object], worker_network)) != plan.worker_ipv4
    ):
        raise RuntimeError('worker address differs from the frozen plan')

    mount_by_destination = {
        mount.get('Destination'): mount
        for mount in mounts
        if isinstance(mount, dict) and isinstance(mount.get('Destination'), str)
    }
    if set(mount_by_destination) != {str(_CONTAINER_INPUT), str(_CONTAINER_OUTPUT)}:
        raise RuntimeError('worker received an unexpected host bind mount')
    input_mount = mount_by_destination[str(_CONTAINER_INPUT)]
    output_mount = mount_by_destination[str(_CONTAINER_OUTPUT)]
    if input_mount.get('Source') != str(plan.public_input) or input_mount.get('RW') is not False:
        raise RuntimeError('worker public input mount is not the frozen read-only source')
    if output_mount.get('Source') != str(plan.private_output) or output_mount.get('RW') is not True:
        raise RuntimeError('worker output mount is not the frozen dedicated write channel')
    if input_mount.get('Propagation') != 'rprivate' or output_mount.get('Propagation') != 'rprivate':
        raise RuntimeError('worker bind mounts must use private propagation')


def _inspection_networks(inspection: Mapping[str, object]) -> Mapping[str, object]:
    settings = inspection.get('NetworkSettings')
    networks = settings.get('Networks') if isinstance(settings, dict) else None
    if not isinstance(networks, dict):
        raise RuntimeError('container inspection omitted network attachments')
    return cast(Mapping[str, object], networks)


def _inspection_string_set(value: object, label: str) -> set[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise RuntimeError(f'container inspection returned invalid {label}')
    return set(cast(list[str], value))


def _configured_network_address(network: Mapping[str, object]) -> object:
    address = network.get('IPAddress')
    if address:
        return address
    ipam = network.get('IPAMConfig')
    return ipam.get('IPv4Address') if isinstance(ipam, dict) else None


def _redact_container_environment(inspection: Mapping[str, object]) -> Mapping[str, object]:
    redacted = json.loads(json.dumps(inspection))
    if not isinstance(redacted, dict):  # pragma: no cover - mapping serialized above
        raise RuntimeError('container inspection was not JSON-compatible')
    config = redacted.get('Config')
    if isinstance(config, dict) and 'Env' in config:
        environment = config.get('Env')
        config['Env'] = [str(item).split('=', 1)[0] for item in environment] if isinstance(environment, list) else []
    return redacted


def _read_isolated_submission(path: Path, maximum_bytes: int) -> str | None:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except FileNotFoundError:
        return None
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError('isolated harness submission must be a regular file')
        if metadata.st_size > maximum_bytes:
            raise ValueError('isolated harness submission exceeded its output limit')
        with os.fdopen(descriptor, 'r', encoding='utf-8') as source:
            descriptor = -1
            return source.read(maximum_bytes + 1)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
