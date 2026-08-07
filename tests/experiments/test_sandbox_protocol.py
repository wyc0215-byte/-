import pytest

from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.sandbox_protocol import (
    PROTOCOL_VERSION,
    SandboxLaunchRequest,
    SandboxLimits,
    launch_nonce_hash,
)
from personal_agent.experiments.windows_sandbox import (
    BrokerConfiguration,
    UnavailableSandboxBroker,
    WindowsSandbox,
)


def request() -> SandboxLaunchRequest:
    digest = "a" * 64
    return SandboxLaunchRequest(
        protocol_version=PROTOCOL_VERSION,
        run_id="run-1",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        executable="trusted-runtime",
        argv=("-m", "pytest"),
        cwd_relative_path="tests",
        workspace_relative_path="candidate-1",
        temp_relative_path="candidate-1",
        artifact_label="run-1",
        command_plan_hash=digest,
        registry_snapshot_hash=digest,
        policy_snapshot_hash=digest,
        launch_nonce_hash=launch_nonce_hash("nonce-1"),
        limits=SandboxLimits(1000, 1024, 4096, 2, 1024 * 1024),
        environment={"LC_ALL": "C.UTF-8"},
    )


def test_request_hash_is_deterministic_and_forbids_proxy_environment() -> None:
    assert request().request_hash == request().request_hash
    with pytest.raises(ExperimentContractError):
        SandboxLaunchRequest(
            **{**request().__dict__, "environment": {"HTTPS_PROXY": "https://proxy"}}
        )


def test_unavailable_broker_never_launches() -> None:
    broker = UnavailableSandboxBroker()
    evidence = broker.preflight()
    assert not evidence.supported
    with pytest.raises(ExperimentContractError):
        broker.launch(request())


def test_windows_sandbox_requires_configuration_and_verified_preflight(tmp_path) -> None:
    root_names = ("workspace", "artifact", "rollback", "reference", "temp")
    roots = tuple(tmp_path / name for name in root_names)
    for root in roots:
        root.mkdir()
    sandbox = WindowsSandbox(roots)
    assert sandbox.check().reason_code == "windows_sandbox_principal_unavailable"


def test_broker_configuration_is_pinned() -> None:
    with pytest.raises(ExperimentContractError):
        BrokerConfiguration("pipe", PROTOCOL_VERSION, "not-a-hash", "policy")
    configuration = BrokerConfiguration("pipe", PROTOCOL_VERSION, "a" * 64, "policy")
    assert configuration.require_signed
