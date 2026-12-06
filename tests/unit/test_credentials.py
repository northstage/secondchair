import os
import stat

import pytest

from secondchair.credentials import resolve_api_key


def test_secondchair_env_wins_over_anthropic_env(tmp_path):
    key = resolve_api_key({"SECONDCHAIR_API_KEY": "a", "ANTHROPIC_API_KEY": "b"}, tmp_path / "none")
    assert (key.value, key.source) == ("a", "env:SECONDCHAIR_API_KEY")


def test_anthropic_env_is_used(tmp_path):
    assert resolve_api_key({"ANTHROPIC_API_KEY": " k "}, tmp_path / "none").value == "k"


def test_key_file_is_used_when_no_env(tmp_path):
    f = tmp_path / "api_key"
    f.write_text("filekey\n")
    f.chmod(0o600)
    key = resolve_api_key({}, f)
    assert key.value == "filekey" and key.source.startswith("file:")


@pytest.mark.skipif(os.name != "posix", reason="permission bits")
def test_key_file_readable_by_others_is_refused(tmp_path):
    f = tmp_path / "api_key"
    f.write_text("filekey")
    f.chmod(0o644)
    with pytest.raises(RuntimeError, match="chmod 600"):
        resolve_api_key({}, f)


def test_no_key_anywhere(tmp_path):
    key = resolve_api_key({}, tmp_path / "missing")
    assert key.value is None and key.source == "none"


def test_repr_never_contains_the_key():
    assert "sekret" not in repr(resolve_api_key({"ANTHROPIC_API_KEY": "sekret"}))
