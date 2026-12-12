"""Unregistered Vision paper adapter; one explicit process, no discovery or retry."""
from dataclasses import asdict, dataclass, field
import json
from typing import Any

from app.domain import prepared_review
from app.domain.journal_exchange import preserved_json
from app.services.providers.base import ProviderError, ProviderOutputError, ProviderRequest, ProviderResult
from app.services.providers.codex_cli_completion import read_completion
from app.services.providers.codex_journal_process import CliRuntime
from app.services.providers.codex_prepared_review_vision_plan_v4 import build_plan
from app.services.providers.codex_vision_completion import from_process
from app.services.codex_cli_report_draft import CliExecResult
from app.services.providers.codex_vision_wire import PROFILE_V4


@dataclass(frozen=True, init=False)
class CodexPreparedVisionProvider:
    model: str
    reasoning_effort: str
    timeout_seconds: float
    _runtime: CliRuntime = field(repr=False)
    _contract_json: str = field(repr=False)
    _stdin: str = field(repr=False)
    _schema: str = field(repr=False)
    _manifest_json: str = field(repr=False)

    @property
    def provider_name(self) -> str:
        return "codex_cli"

    def __init__(self, contract: dict[str, Any], *, runtime: CliRuntime, reasoning_effort: str, timeout_seconds: float) -> None:
        stdin, schema, manifest = build_plan(contract, runtime_identity=runtime.identity(),
            reasoning_effort=reasoning_effort, timeout_seconds=timeout_seconds)
        for key, value in dict(model=manifest["model"], reasoning_effort=reasoning_effort, timeout_seconds=float(timeout_seconds),
            _runtime=runtime, _contract_json=preserved_json(contract), _stdin=stdin, _schema=schema,
            _manifest_json=preserved_json(manifest)).items():
            object.__setattr__(self, key, value)

    def manifest(self) -> dict[str, Any]:
        return json.loads(self._manifest_json)

    def is_configured(self) -> bool:
        return True

    def describe_status(self) -> dict[str, Any]:
        return dict(provider=self.provider_name, model=self.model, live_call_enabled=False,
                    activation="UNREGISTERED_ADAPTER_CONTRACT", authority="NOT_ESTABLISHED")

    def validate_local_runtime(self) -> None:
        self._runtime.verify()

    def _run(self, request: ProviderRequest) -> CliExecResult:
        if preserved_json(asdict(request)) != preserved_json(json.loads(self._contract_json)["provider_request"]):
            raise ValueError("paper_codex_adapter_mismatch")
        return self._runtime.run_vision(request, self._schema, model=self.model,
            effort=self.reasoning_effort, timeout_seconds=self.timeout_seconds, profile=PROFILE_V4)

    def generate_json(self, request: ProviderRequest) -> ProviderResult:
        # This narrow API cannot preserve capture diagnostics, so its historical
        # fail-closed policy remains. The app uses generate_record below.
        response = self._run(request)
        if response.timed_out:
            raise ProviderError("paper_codex_process_outcome_unknown")
        thread_id, usage = read_completion(response.stdout, response.last_message, response.exit_code, error_prefix="paper_codex")
        try:
            raw = response.last_message
            result = ProviderResult(self.provider_name, "not_reported", thread_id, json.loads(raw), usage=usage, raw_text=raw)
            prepared_review.result(json.loads(self._contract_json), result)
            return result
        except (ValueError, TypeError, KeyError, RecursionError):
            raise ProviderOutputError("paper_codex_output_invalid") from None

    def generate_record(self, request: ProviderRequest) -> dict[str, Any]:
        return from_process(json.loads(self._contract_json), self.manifest(), self._run(request))
