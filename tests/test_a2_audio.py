"""Offline Vision tests for a cached modality unknown to the running CLI."""
import pytest

from app.services.providers import codex_vision_completion as cv
from app.services.providers.base import ProviderError
from tests.test_codex_vision_completion import capture, rows, warning

AUDIO = (
    "2026-12-12T14:09:57.972906Z ERROR codex_models_manager::cache: failed to load models cache: "
    "unknown variant `audio`, expected `text` or `image` at line 133 column 15\n"
)


def test_confirmed_turn_retains_both_exact_diagnostics():
    value = cv.assess(capture(stderr=AUDIO), "fixture-vision")
    assert [item["code"] for item in value.diagnostics] == ["MODEL_METADATA_FALLBACK", "MODEL_CACHE_SCHEMA_INVALID"]
    assert value.diagnostics[0]["message"] == warning()["item"]["message"]
    assert value.diagnostics[1] == dict(
        code="MODEL_CACHE_SCHEMA_INVALID", severity="WARNING", message=AUDIO.rstrip("\n"), phase="STARTUP_STDERR"
    )


@pytest.mark.parametrize("fault", [
    "other_variant", "other_expected", "other_source", "wrong_model", "alone", "extra", "duplicate", "prefix",
    "trailing", "exit", "timeout", "no_completion", "mismatch", "out_of_order", "tool", "second_completion", "reused_id",
])
def test_audio_line_does_not_excuse_other_errors(fault):
    events = rows()
    changes = {}
    stderr = AUDIO
    if fault == "other_variant":
        stderr = stderr.replace("audio", "video")
    elif fault == "other_expected":
        stderr = stderr.replace("image", "file")
    elif fault == "other_source":
        stderr = stderr.replace("codex_models_manager", "other")
    elif fault == "wrong_model":
        events[1] = warning("other")
    elif fault == "alone":
        del events[1]
    elif fault == "extra":
        stderr += "ERROR provider failed\n"
    elif fault == "duplicate":
        stderr *= 2
    elif fault == "prefix":
        stderr = "fatal " + stderr
    elif fault == "trailing":
        stderr = stderr[:-1] + " failed\n"
    elif fault == "exit":
        changes["exit_code"] = 1
    elif fault == "timeout":
        changes["timed_out"] = True
    elif fault == "no_completion":
        events.pop()
    elif fault == "mismatch":
        changes["last_message"] = "another answer"
    elif fault == "out_of_order":
        events[1], events[2] = events[2], events[1]
    elif fault == "tool":
        events.insert(3, dict(type="item.completed", item=dict(id="extra", type="command_execution")))
    elif fault == "second_completion":
        events.append(dict(events[-1]))
    elif fault == "reused_id":
        events[3]["item"]["id"] = events[1]["item"]["id"]
    else:
        raise AssertionError(fault)
    with pytest.raises(ProviderError):
        cv.assess(capture(events, stderr=stderr).model_copy(update=changes), "fixture-vision")
