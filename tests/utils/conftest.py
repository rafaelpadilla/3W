"""Fixtures shared by the signing and threew-keys tests."""

import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from ThreeWToolkit.signing import export_public_key, generate_signing_key, sign_file


def kill_agent(home: Path) -> None:
    """Stop the gpg-agent a test keyring may have started."""
    subprocess.run(
        ["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"],
        check=False,
        capture_output=True,
    )


@pytest.fixture
def signed_file(tmp_path: Path) -> Path:
    """A file signed with the session key."""
    path = tmp_path / "payload.bin"
    path.write_bytes(b"3W payload")
    sign_file(path)
    return path


@pytest.fixture(scope="session")
def public_key_file(
    tmp_path_factory: pytest.TempPathFactory, threew_signing_home: str
) -> Path:
    """The session author's public key, as shared with threew-keys export.

    Session-scoped so it is exported from the session home before any
    test switches THREEW_HOME. Tests must not modify it.
    """
    fingerprint, public_key = export_public_key(threew_signing_home)
    path = tmp_path_factory.mktemp("author") / "author.asc"
    path.write_text(public_key)
    return path


@pytest.fixture
def other_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Switch to a fresh, empty 3W home (a different user)."""
    home = tmp_path / "other_home"
    monkeypatch.setenv("THREEW_HOME", str(home))
    yield home
    kill_agent(home / "gnupg")


@pytest.fixture
def make_key(tmp_path: Path) -> Iterator[Callable[[str], tuple[str, Path]]]:
    """Factory creating a key in its own throwaway home.

    Calling ``make_key("Bob")`` returns ``(fingerprint, gnupg_dir)``
    and leaves THREEW_HOME unchanged for the test.
    """
    homes: list[Path] = []

    def factory(name: str) -> tuple[str, Path]:
        home = tmp_path / f"home_{name}"
        homes.append(home / "gnupg")
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("THREEW_HOME", str(home))
            fingerprint = generate_signing_key(name, f"{name.lower()}@example.com")
        return fingerprint, home / "gnupg"

    yield factory
    for home in homes:
        kill_agent(home)


def export_key(gnupg_dir: Path, fingerprint: str, *, secret: bool = False) -> str:
    """Export a key from a keyring with the gpg command."""
    command = "--export-secret-keys" if secret else "--export"
    return subprocess.run(
        [
            "gpg",
            "--homedir",
            str(gnupg_dir),
            "--batch",
            "--armor",
            command,
            fingerprint,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
