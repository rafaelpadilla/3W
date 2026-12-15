import os
import pickle
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from ThreeWToolkit import signing
from ThreeWToolkit.models.sklearn_models import SklearnModels
from ThreeWToolkit.signing import (
    MAX_KEY_DOWNLOAD_BYTES,
    SignatureError,
    SigningError,
    UntrustedSignerError,
    fetch_key,
    format_fingerprint,
    generate_signing_key,
    gnupg_home,
    import_secret_key,
    list_trusted_keys,
    read_verified,
    set_signing_key,
    sign_file,
    signature_path,
    signing_key,
    trust_key,
    untrust_key,
    verify_file,
)
from ThreeWToolkit.utils.model_recorder import ModelRecorder

from .conftest import export_key, kill_agent

MakeKey = Callable[[str], tuple[str, Path]]

pytestmark = pytest.mark.skipif(
    shutil.which("gpg") is None, reason="gpg is not installed"
)


class TinySklearnModel(SklearnModels):
    """Minimal picklable SklearnModels subclass."""

    def __init__(self, value: int = 1) -> None:
        self.value = value


class TestHomeLayout:
    def test_default_home_is_dot_3w(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Without THREEW_HOME, the keyring lives in ~/.3w/gnupg."""
        monkeypatch.delenv("THREEW_HOME")
        monkeypatch.setenv("HOME", str(tmp_path))
        assert gnupg_home() == tmp_path / ".3w" / "gnupg"

    def test_keyring_is_private(self, other_home: Path) -> None:
        """The created keyring directory has mode 0700."""
        home = gnupg_home()
        assert home == other_home / "gnupg"
        assert stat.S_IMODE(home.stat().st_mode) == 0o700

    def test_format_fingerprint(self) -> None:
        """Fingerprints are shown in groups of four."""
        assert format_fingerprint("abcd 1234ef56") == "ABCD 1234 EF56"


class TestSignAndVerify:
    def test_roundtrip(self, signed_file: Path, threew_signing_home: str) -> None:
        """A signed file verifies and returns the signer fingerprint."""
        assert signature_path(signed_file).exists()
        assert verify_file(signed_file) == threew_signing_home

    def test_public_key_not_bundled(self, signed_file: Path) -> None:
        """Signing writes only the .sig, never the public key."""
        siblings = sorted(p.name for p in signed_file.parent.iterdir())
        assert siblings == ["payload.bin", "payload.bin.sig"]

    def test_unknown_signer_hint_points_to_author_sources(
        self, signed_file: Path, other_home: Path
    ) -> None:
        """The error suggests getting the key from the author."""
        with pytest.raises(UntrustedSignerError) as excinfo:
            verify_file(signed_file)
        message = str(excinfo.value)
        assert "--url https://github.com/<user>.gpg" in message
        assert ".pkl.asc" not in message and "payload.bin.asc" not in message

    def test_tampered_file_fails(self, signed_file: Path) -> None:
        """Changing one byte breaks the signature."""
        signed_file.write_bytes(b"3W paylOad")
        with pytest.raises(SignatureError, match="signature bad"):
            verify_file(signed_file)

    def test_missing_signature_fails(self, tmp_path: Path) -> None:
        """An unsigned file is rejected."""
        path = tmp_path / "unsigned.bin"
        path.write_bytes(b"data")
        with pytest.raises(SignatureError, match="No signature found"):
            verify_file(path)

    def test_missing_file_raises_file_not_found(self, tmp_path: Path) -> None:
        """A missing file is not reported as a signature problem."""
        with pytest.raises(FileNotFoundError):
            verify_file(tmp_path / "nope.bin")

    def test_read_verified_returns_bytes(self, signed_file: Path) -> None:
        """read_verified returns the exact verified content."""
        assert read_verified(signed_file) == b"3W payload"

    def test_verify_signature_false_skips_check(self, tmp_path: Path) -> None:
        """verify_signature=False reads unsigned files."""
        path = tmp_path / "unsigned.bin"
        path.write_bytes(b"data")
        assert read_verified(path, verify_signature=False) == b"data"

    def test_no_secret_key(self, other_home: Path, tmp_path: Path) -> None:
        """Signing without a key gives an actionable error."""
        path = tmp_path / "x.bin"
        path.write_bytes(b"x")
        with pytest.raises(SigningError, match="generate_signing_key"):
            sign_file(path)


class TestTrust:
    def test_unknown_signer_rejected(self, signed_file: Path, other_home: Path) -> None:
        """Another user's keyring does not know the signer."""
        with pytest.raises(UntrustedSignerError, match="threew-keys trust"):
            verify_file(signed_file)

    def test_trust_key_then_untrust(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        threew_signing_home: str,
    ) -> None:
        """Trusting the bundled key is permanent until untrusted."""
        fingerprint = trust_key(public_key_file, confirm=False)
        assert fingerprint == threew_signing_home
        assert fingerprint in list_trusted_keys()
        assert verify_file(signed_file) == fingerprint

        untrust_key(fingerprint)
        assert fingerprint not in list_trusted_keys()
        with pytest.raises(UntrustedSignerError):
            verify_file(signed_file)

    def test_trust_key_asks_and_can_decline(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        threew_signing_home: str,
    ) -> None:
        """The prompt shows the fingerprint, and 'no' trusts nothing."""
        prompts: list[str] = []

        def decline(prompt: str) -> bool:
            prompts.append(prompt)
            return False

        with pytest.raises(SigningError, match="not trusted"):
            trust_key(public_key_file, ask=decline)
        assert format_fingerprint(threew_signing_home) in prompts[0]
        assert list_trusted_keys() == []

    def test_imported_but_untrusted_key_rejected(
        self, public_key_file: Path, signed_file: Path, other_home: Path
    ) -> None:
        """Importing a key with plain gpg is not enough to trust it."""
        fingerprint = trust_key(public_key_file, confirm=False)
        untrust_key(fingerprint)
        with pytest.raises(UntrustedSignerError, match="not trusted"):
            verify_file(signed_file)

    def test_gpg_ownertrust_is_ignored(
        self, public_key_file: Path, signed_file: Path, other_home: Path
    ) -> None:
        """Ultimate trust in gpg itself does not make a signer trusted."""
        fingerprint = trust_key(public_key_file, confirm=False)
        untrust_key(fingerprint)
        subprocess.run(
            ["gpg", "--homedir", str(gnupg_home()), "--import-ownertrust"],
            input=f"{fingerprint}:6:\n",
            text=True,
            check=True,
            capture_output=True,
        )
        with pytest.raises(UntrustedSignerError, match="not trusted"):
            verify_file(signed_file)

    def test_trust_key_picks_one_of_several(
        self,
        public_key_file: Path,
        signed_file: Path,
        other_home: Path,
        tmp_path: Path,
        make_key: MakeKey,
        threew_signing_home: str,
    ) -> None:
        """From a multi-key file, only the chosen key is imported."""
        bob, bob_dir = make_key("Bob")
        bundle = tmp_path / "bundle.asc"
        bundle.write_text(public_key_file.read_text() + export_key(bob_dir, bob))

        with pytest.raises(SigningError, match="exactly one") as excinfo:
            trust_key(bundle, confirm=False)
        assert bob in str(excinfo.value)
        assert threew_signing_home in str(excinfo.value)

        spaced = format_fingerprint(threew_signing_home).lower()
        assert trust_key(bundle, fingerprint=spaced, confirm=False) == (
            threew_signing_home
        )
        assert list_trusted_keys() == [threew_signing_home]
        assert set(signing.key_uids()) == {threew_signing_home}
        assert verify_file(signed_file) == threew_signing_home

    def test_trust_key_unknown_fingerprint(
        self, public_key_file: Path, signed_file: Path, other_home: Path
    ) -> None:
        """A fingerprint that is not in the file is an error."""
        with pytest.raises(SigningError, match="is not in"):
            trust_key(public_key_file, fingerprint="A" * 40, confirm=False)
        assert list_trusted_keys() == []

    def test_swapped_key_and_signature_rejected(
        self,
        signed_file: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An attacker re-signing with their own bundled key fails."""
        legit_home = os.environ["THREEW_HOME"]

        attacker_home = tmp_path / "attacker"
        monkeypatch.setenv("THREEW_HOME", str(attacker_home))
        try:
            generate_signing_key("Mallory", "mallory@example.com")
            signed_file.write_bytes(b"malicious payload")
            sign_file(signed_file)  # replaces the .sig
        finally:
            kill_agent(attacker_home / "gnupg")

        monkeypatch.setenv("THREEW_HOME", legit_home)
        with pytest.raises(UntrustedSignerError):
            verify_file(signed_file)

    def test_trust_key_rejects_empty_file(
        self, other_home: Path, tmp_path: Path
    ) -> None:
        """A key file must hold exactly one key."""
        empty = tmp_path / "empty.asc"
        empty.write_text("")
        with pytest.raises(SigningError, match="exactly one"):
            trust_key(empty, confirm=False)


class TestSigningKey:
    def test_generate_sets_signing_key(self, other_home: Path, tmp_path: Path) -> None:
        """The newest generated key signs, and the choice can change."""
        first = generate_signing_key("First", "first@example.com")
        second = generate_signing_key("Second", "second@example.com")
        assert signing_key() == second

        set_signing_key(first)
        path = tmp_path / "x.bin"
        path.write_bytes(b"x")
        sign_file(path)
        assert verify_file(path) == first

    def test_several_keys_without_choice_is_an_error(self, other_home: Path) -> None:
        """With several keys and no choice, signing does not guess."""
        generate_signing_key("First", "first@example.com")
        generate_signing_key("Second", "second@example.com")
        (other_home / "signing_key").unlink()
        with pytest.raises(SigningError, match="threew-keys use"):
            signing_key()

    def test_single_key_needs_no_choice(self, other_home: Path) -> None:
        """A lone secret key is used even without the choice file."""
        fingerprint = generate_signing_key("Only", "only@example.com")
        (other_home / "signing_key").unlink()
        assert signing_key() == fingerprint

    def test_set_unknown_key_fails(self, other_home: Path) -> None:
        """Only secret keys in the 3W keyring can be chosen."""
        with pytest.raises(SigningError, match="matches 0"):
            set_signing_key("B" * 40)

    def test_import_secret_key(
        self, other_home: Path, tmp_path: Path, make_key: MakeKey
    ) -> None:
        """An exported secret key can be reused to sign."""
        carol, carol_dir = make_key("Carol")
        secret = tmp_path / "secret.asc"
        secret.write_text(export_key(carol_dir, carol, secret=True))

        assert import_secret_key(secret) == carol
        assert signing_key() == carol
        assert carol in list_trusted_keys()
        path = tmp_path / "x.bin"
        path.write_bytes(b"x")
        sign_file(path)
        assert verify_file(path) == carol

    def test_import_secret_rejects_public_key(
        self, public_key_file: Path, signed_file: Path, other_home: Path
    ) -> None:
        """A public key file cannot be imported as a signing key."""
        with pytest.raises(SigningError, match="exactly one secret key"):
            import_secret_key(public_key_file)


class FakeResponse:
    """Minimal stand-in for a streamed requests.Response."""

    def __init__(self, body: bytes, url: str, status: int = 200) -> None:
        self.body = body
        self.url = url
        self.status = status

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise signing.requests.HTTPError(f"{self.status} error")

    def iter_content(self, chunk_size: int) -> list[bytes]:
        return [
            self.body[i : i + chunk_size] for i in range(0, len(self.body), chunk_size)
        ]


class TestFetchKey:
    def _serve(
        self, monkeypatch: pytest.MonkeyPatch, response: FakeResponse
    ) -> list[str]:
        calls: list[str] = []

        def fake_get(url: str, **kwargs: object) -> FakeResponse:
            calls.append(url)
            return response

        monkeypatch.setattr(signing.requests, "get", fake_get)
        return calls

    def test_downloads_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An HTTPS URL returns the key text."""
        url = "https://github.com/someone.gpg"
        calls = self._serve(monkeypatch, FakeResponse(b"KEY DATA", url))
        assert fetch_key(url) == "KEY DATA"
        assert calls == [url]

    def test_rejects_http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Plain HTTP is refused before any request."""
        calls = self._serve(monkeypatch, FakeResponse(b"", "http://x"))
        with pytest.raises(SigningError, match="plain HTTP"):
            fetch_key("http://example.com/key.asc")
        assert calls == []

    def test_rejects_redirect_to_http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A redirect to plain HTTP is refused."""
        self._serve(monkeypatch, FakeResponse(b"KEY", "http://evil.example"))
        with pytest.raises(SigningError, match="non-HTTPS"):
            fetch_key("https://example.com/key.asc")

    def test_rejects_large_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Responses over 1 MiB are refused."""
        url = "https://example.com/key.asc"
        body = b"x" * (MAX_KEY_DOWNLOAD_BYTES + 1)
        self._serve(monkeypatch, FakeResponse(body, url))
        with pytest.raises(SigningError, match="larger than 1 MiB"):
            fetch_key(url)

    def test_http_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Server errors become SigningError."""
        url = "https://example.com/missing.asc"
        self._serve(monkeypatch, FakeResponse(b"", url, status=404))
        with pytest.raises(SigningError, match="Could not download"):
            fetch_key(url)


class TestModelIntegration:
    def test_model_save_signs_and_load_verifies(self, tmp_path: Path) -> None:
        """SklearnModels.save signs; load verifies."""
        path = TinySklearnModel(7).save(tmp_path / "model.pkl")
        assert signature_path(path).exists()
        loaded = TinySklearnModel.load(path)
        assert isinstance(loaded, TinySklearnModel)
        assert loaded.value == 7

    def test_unsigned_model_needs_verify_signature_false(self, tmp_path: Path) -> None:
        """Models saved with sign=False only load with verify_signature=False."""
        path = TinySklearnModel().save(tmp_path / "model.pkl", sign=False)
        assert not signature_path(path).exists()
        with pytest.raises(SignatureError):
            TinySklearnModel.load(path)
        loaded = TinySklearnModel.load(path, verify_signature=False)
        assert isinstance(loaded, TinySklearnModel)
        assert loaded.value == 1

    def test_tampered_model_never_unpickled(self, tmp_path: Path) -> None:
        """A replaced pickle is rejected before unpickling."""
        path = TinySklearnModel().save(tmp_path / "model.pkl")
        path.write_bytes(pickle.dumps(TinySklearnModel(99)))
        with pytest.raises(SignatureError):
            TinySklearnModel.load(path)

    def test_recorder_returns_real_path(self, tmp_path: Path) -> None:
        """save_model returns the path with the added extension."""
        path = ModelRecorder.save_model(TinySklearnModel(), tmp_path / "exp")
        assert path == tmp_path / "exp.pkl"
        assert path.exists()
        assert signature_path(path).exists()
        assert ModelRecorder.load_model(path).value == 1  # type: ignore[attr-defined]

    def test_recorder_transform_roundtrip(self, tmp_path: Path) -> None:
        """Transforms are signed and verified too."""
        transform = {"scale": 2.0}
        path = ModelRecorder.save_transform(
            transform,  # type: ignore[arg-type]
            tmp_path / "t.pkl",
        )
        assert signature_path(path).exists()
        assert ModelRecorder.load_transform(path) == transform

        path.write_bytes(pickle.dumps({"scale": 3.0}))
        with pytest.raises(SignatureError):
            ModelRecorder.load_transform(path)
        assert ModelRecorder.load_transform(path, verify_signature=False) == {
            "scale": 3.0
        }

    def test_gpg_missing_gives_clear_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A missing gpg binary produces an actionable SigningError."""

        def broken(*args: object, **kwargs: object) -> None:
            raise OSError("gpg not found")

        monkeypatch.setattr(signing.gnupg, "GPG", broken)
        path = tmp_path / "x.bin"
        path.write_bytes(b"x")
        with pytest.raises(SigningError, match="Install GnuPG"):
            sign_file(path)
