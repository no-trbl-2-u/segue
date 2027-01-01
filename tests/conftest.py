import pytest

from segue import youtube


@pytest.fixture(autouse=True)
def no_saved_sign_in(tmp_path, monkeypatch):
    """No test may find or use the owner's Google sign-in."""
    monkeypatch.setattr(youtube, "token_file", lambda: tmp_path / "token.json")
