"""Tests for the autouse fixtures in conftest.py that keep the suite away
from Wikipedia and from the developer's own files."""

import types
from pathlib import Path

import pytest

import fetch
import throttle


def test_unstubbed_request_fails_the_test():
    with pytest.raises(pytest.fail.Exception, match="Unstubbed HTTP request to .*Bolt"):
        fetch.fetch_page_source(fetch.get_session(), "Usain Bolt")


@pytest.mark.parametrize(
    ("module", "constants"),
    [
        (fetch, {"CACHE_FILE", "IMAGE_CACHE_FILE"}),
        (throttle, {"LOCK_FILE"}),
    ],
    ids=["fetch", "throttle"],
)
def test_state_files_are_in_the_tests_own_directory(
    tmp_path, module: types.ModuleType, constants
):
    # The exact set of names, so that a new state file has to be isolated
    # in conftest.py, too.
    paths = {
        name: Path(value)
        for name, value in vars(module).items()
        if name.endswith("_FILE")
    }
    assert paths.keys() == constants
    assert {path.parent for path in paths.values()} == {tmp_path}
