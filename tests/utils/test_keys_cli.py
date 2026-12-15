import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from ThreeWToolkit import keys_cli, signing
from ThreeWToolkit.keys_cli import main
from ThreeWToolkit.signing import (
    format_fingerprint,
    list_trusted_keys,
    signing_key,
)

from .conftest import export_key

pytestmark = pytest.mark.skipif(
    shutil.which("gpg") is None, reason="gpg is not installed"
)

MakeKey = Callable[[str], tuple[str, Path]]


def _answer(monkeypatch: pytest.MonkeyPatch, reply: str) -> list[str]:
    """Answer every input() prompt with ``reply``; return the prompts."""
    prompts: list[str] = []

    def fake_input(prompt: str) -> str:
        prompts.append(prompt)
        return reply

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


class TestGenerate:
    def test_generate(
        self, other_home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """generate creates, trusts and selects a key."""
        assert main(["generate", "--name", "Ana", "--email", "ana@example.com"]) == 0
        fingerprint = signing_key()
        assert list_trusted_keys() == [fingerprint]
        assert format_fingerprint(fingerprint) in capsys.readouterr().out

    def test_generate_with_passphrase(
        self, other_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The passphrase is read with getpass and passed to gpg."""
        monkeypatch.setattr(keys_cli.getpass, "getpass", lambda prompt: "s3cret")
        seen: dict[str, str | None] = {}

        def fake_generate(
            name: str, email: str, passphrase: str | None, expire_date: str
        ) -> str:
            seen["passphrase"] = passphrase
            return "A" * 40

        monkeypatch.setattr(signing, "generate_signing_key", fake_generate)
        assert main(["generate", "--name", "A", "--email", "a@x", "--passphrase"]) == 0
        assert seen["passphrase"] == "s3cret"

    def test_passphrase_mismatch(
        self,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Different passphrases abort without creating a key."""
        answers = iter(["one", "two"])
        monkeypatch.setattr(keys_cli.getpass, "getpass", lambda prompt: next(answers))
        code = main(["generate", "--name", "A", "--email", "a@x", "--passphrase"])
        assert code == 1
        assert "do not match" in capsys.readouterr().err
        assert list_trusted_keys() == []


class TestUseAndImport:
    def test_use_switches_signing_key(self, other_home: Path) -> None:
        """use selects which secret key signs."""
        main(["generate", "--name", "One", "--email", "one@example.com"])
        first = signing_key()
        main(["generate", "--name", "Two", "--email", "two@example.com"])
        assert signing_key() != first
        assert main(["use", first]) == 0
        assert signing_key() == first

    def test_import_secret(
        self, other_home: Path, tmp_path: Path, make_key: MakeKey
    ) -> None:
        """import-secret makes an existing key the signing key."""
        carol, carol_dir = make_key("Carol")
        secret = tmp_path / "secret.asc"
        secret.write_text(export_key(carol_dir, carol, secret=True))
        assert main(["import-secret", str(secret)]) == 0
        assert signing_key() == carol


class TestTrustCommands:
    def test_trust_list_untrust(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        threew_signing_home: str,
    ) -> None:
        """A confirmed key is listed, then removed with untrust."""
        prompts = _answer(monkeypatch, "y")
        assert main(["trust", str(public_key_file)]) == 0
        assert format_fingerprint(threew_signing_home) in prompts[0]
        capsys.readouterr()

        assert main(["list"]) == 0
        out = capsys.readouterr().out
        assert format_fingerprint(threew_signing_home) in out
        assert "3W Tests" in out

        assert main(["untrust", threew_signing_home]) == 0
        assert list_trusted_keys() == []

    def test_trust_declined(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Answering no trusts nothing and exits with 1."""
        _answer(monkeypatch, "n")
        assert main(["trust", str(public_key_file)]) == 1
        assert list_trusted_keys() == []

    def test_trust_yes_skips_prompt(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        threew_signing_home: str,
    ) -> None:
        """--yes trusts without asking, as in CI."""
        prompts = _answer(monkeypatch, "n")
        code = main(
            [
                "trust",
                str(public_key_file),
                "--fingerprint",
                threew_signing_home,
                "--yes",
            ]
        )
        assert code == 0
        assert prompts == []
        assert list_trusted_keys() == [threew_signing_home]

    def test_trust_wrong_fingerprint(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A fingerprint mismatch is reported without a traceback."""
        code = main(
            [
                "trust",
                str(public_key_file),
                "--fingerprint",
                "C" * 40,
                "--yes",
            ]
        )
        assert code == 1
        err = capsys.readouterr().err
        assert err.startswith("threew-keys: ")
        assert "Traceback" not in err
        assert list_trusted_keys() == []

    def test_trust_from_url(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        threew_signing_home: str,
    ) -> None:
        """--url downloads the key and trusts the chosen fingerprint."""
        key_text = public_key_file.read_text()
        urls: list[str] = []

        def fake_fetch(url: str) -> str:
            urls.append(url)
            return key_text

        monkeypatch.setattr(signing, "fetch_key", fake_fetch)
        url = "https://github.com/someone.gpg"
        code = main(["trust", "--url", url, "--fingerprint", threew_signing_home, "-y"])
        assert code == 0
        assert urls == [url]
        assert list_trusted_keys() == [threew_signing_home]

    def test_url_errors_name_the_url(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        make_key: MakeKey,
        threew_signing_home: str,
    ) -> None:
        """With several keys and no choice, the error shows the URL."""
        bob, bob_dir = make_key("Bob")
        bundle = public_key_file.read_text() + export_key(bob_dir, bob)
        monkeypatch.setattr(signing, "fetch_key", lambda url: bundle)

        url = "https://github.com/someone.gpg"
        assert main(["trust", "--url", url, "-y"]) == 1
        err = capsys.readouterr().err
        assert f"{url} holds 2 public keys" in err
        assert "downloaded.asc" not in err
        assert bob in err
        assert threew_signing_home in err
        assert list_trusted_keys() == []

    def test_trust_needs_one_source(self) -> None:
        """trust takes a file or --url, not both and not neither."""
        with pytest.raises(SystemExit) as excinfo:
            main(["trust"])
        assert excinfo.value.code == 2
        with pytest.raises(SystemExit):
            main(["trust", "key.asc", "--url", "https://x"])

    def test_untrust_unknown(
        self, other_home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Untrusting a key that is not trusted is an error."""
        assert main(["untrust", "D" * 40]) == 1
        assert "not in the trusted list" in capsys.readouterr().err

    def test_list_empty(
        self, other_home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An empty home says so."""
        assert main(["list"]) == 0
        assert "No trusted keys" in capsys.readouterr().out


class TestVerify:
    def test_verify_mixed(
        self,
        signed_file: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Good files print OK; any failure makes the exit status 1."""
        assert main(["verify", str(signed_file)]) == 0
        assert capsys.readouterr().out.startswith("OK")

        unsigned = tmp_path / "unsigned.bin"
        unsigned.write_bytes(b"x")
        assert main(["verify", str(signed_file), str(unsigned)]) == 1
        captured = capsys.readouterr()
        assert "OK" in captured.out
        assert f"FAIL {unsigned}" in captured.err

    def test_verify_tampered_and_missing(
        self,
        signed_file: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Tampered and missing files both fail."""
        signed_file.write_bytes(b"changed")
        missing = tmp_path / "missing.pkl"
        assert main(["verify", str(signed_file), str(missing)]) == 1
        err = capsys.readouterr().err
        assert f"FAIL {signed_file}" in err
        assert f"FAIL {missing}" in err


class TestExport:
    def test_export_stdout(
        self,
        capsys: pytest.CaptureFixture[str],
        threew_signing_home: str,
    ) -> None:
        """export prints the armored key and the fingerprint."""
        assert main(["export"]) == 0
        captured = capsys.readouterr()
        assert "BEGIN PGP PUBLIC KEY BLOCK" in captured.out
        assert format_fingerprint(threew_signing_home) in captured.err

    def test_export_to_file(
        self,
        tmp_path: Path,
        threew_signing_home: str,
    ) -> None:
        """-o writes a key file another user can trust."""
        out = tmp_path / "me.asc"
        assert main(["export", "-o", str(out)]) == 0
        assert "BEGIN PGP PUBLIC KEY BLOCK" in out.read_text()


class TestEntryPoint:
    def test_module_runs(self) -> None:
        """python -m ThreeWToolkit.keys_cli shows the help."""
        result = subprocess.run(
            [sys.executable, "-m", "ThreeWToolkit.keys_cli", "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "threew-keys" in result.stdout
        assert "trust" in result.stdout
