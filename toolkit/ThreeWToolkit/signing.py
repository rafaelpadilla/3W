"""GPG signing and verification for saved models and transforms.

Pickled models can execute arbitrary code when loaded, so the toolkit
signs every file it saves and verifies the signature before loading.

Saving ``model.pkl`` also writes ``model.pkl.sig``, an ASCII-armored
detached signature. The signer's public key is not bundled: authors
share it separately (``threew-keys export``, their GitHub account,
their repository), so it does not travel through the same channel as
the model.

Everything else lives in the 3W home, ``$THREEW_HOME`` (default
``~/.3w``), which is separate from your personal ``~/.gnupg``::

    gnupg/                 # 3W keyring
    trusted_fingerprints   # the only source of trust, one per line
    signing_key            # fingerprint of the key used to sign

A key is trusted only after it is accepted explicitly with
:func:`trust_key`. Keys are usually managed with the ``threew-keys``
command, a thin wrapper over this module.
"""

import logging
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

import gnupg
import requests

logger = logging.getLogger(__name__)

SIGNATURE_SUFFIX = ".sig"
TRUSTED_FINGERPRINTS_FILE = "trusted_fingerprints"
SIGNING_KEY_FILE = "signing_key"

ENV_HOME = "THREEW_HOME"

MAX_KEY_DOWNLOAD_BYTES = 1024 * 1024

_DEFAULT_HOME = Path("~/.3w")


class SigningError(Exception):
    """Base error for signing, verification and key management."""


class SignatureError(SigningError):
    """A signature is missing, malformed, or does not match the file."""


class UntrustedSignerError(SignatureError):
    """The signature is valid but the signing key is not trusted.

    Attributes:
        fingerprint: Fingerprint (or key id, if the key is unknown) of
            the signer.
    """

    def __init__(self, message: str, fingerprint: str) -> None:
        super().__init__(message)
        self.fingerprint = fingerprint


def _private_dir(path: Path) -> Path:
    """Create ``path`` (and parents) and restrict it to its owner."""
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def threew_home() -> Path:
    """Return the 3W config directory, creating it if needed.

    Returns:
        ``$THREEW_HOME`` or ``~/.3w``, with mode 0700.
    """
    raw = os.environ.get(ENV_HOME) or str(_DEFAULT_HOME)
    return _private_dir(Path(raw).expanduser())


def gnupg_home() -> Path:
    """Return the 3W keyring directory, creating it if needed.

    Returns:
        ``$THREEW_HOME/gnupg``, with mode 0700 as gpg requires.
    """
    return _private_dir(threew_home() / "gnupg")


def _make_gpg(home: Path) -> gnupg.GPG:
    """Build a GPG handle bound to the keyring in ``home``."""
    try:
        return gnupg.GPG(gnupghome=str(home))
    except (OSError, ValueError) as exc:
        raise SigningError(
            "Could not run gpg. Install GnuPG to sign and verify models, "
            "or pass sign=False / verify_signature=False to skip signing "
            "or verification."
        ) from exc


def _gpg() -> gnupg.GPG:
    """Build a GPG handle bound to the 3W keyring."""
    return _make_gpg(gnupg_home())


def normalize_fingerprint(fingerprint: str) -> str:
    """Remove spaces and upper-case a fingerprint."""
    return fingerprint.replace(" ", "").upper()


_normalize = normalize_fingerprint


def format_fingerprint(fingerprint: str) -> str:
    """Format a fingerprint in groups of four for reading aloud.

    Args:
        fingerprint: Fingerprint, with or without spaces.

    Returns:
        E.g. ``"3A4F 9C21 ... 5C33"``.
    """
    fpr = _normalize(fingerprint)
    return " ".join(fpr[i : i + 4] for i in range(0, len(fpr), 4))


def signature_path(path: str | Path) -> Path:
    """Return the detached signature path for ``path``."""
    path = Path(path)
    return path.with_name(path.name + SIGNATURE_SUFFIX)


def _trusted_file() -> Path:
    return threew_home() / TRUSTED_FINGERPRINTS_FILE


def _signing_key_file() -> Path:
    return threew_home() / SIGNING_KEY_FILE


def list_trusted_keys() -> list[str]:
    """List fingerprints trusted to sign models.

    Returns:
        Fingerprints from ``$THREEW_HOME/trusted_fingerprints``, in
        file order, without duplicates.
    """
    fingerprints: list[str] = []
    trusted_file = _trusted_file()
    if trusted_file.exists():
        for line in trusted_file.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                fingerprints.append(_normalize(line))
    return list(dict.fromkeys(fingerprints))


def _add_trusted(fingerprint: str) -> None:
    if fingerprint in list_trusted_keys():
        return
    with _trusted_file().open("a") as f:
        f.write(fingerprint + "\n")


def untrust_key(fingerprint: str) -> None:
    """Remove a fingerprint from the trusted-fingerprint file.

    The key stays in the keyring, but its signatures are no longer
    accepted.

    Args:
        fingerprint: Fingerprint to remove.
    """
    target = _normalize(fingerprint)
    trusted_file = _trusted_file()
    if not trusted_file.exists():
        return
    kept = [
        line
        for line in trusted_file.read_text().splitlines()
        if line.strip() and _normalize(line.split("#", 1)[0]) != target
    ]
    trusted_file.write_text("".join(f"{line}\n" for line in kept))


def _default_confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in {"y", "yes"}


def _describe(keys: list[dict]) -> str:
    return "; ".join(
        f"{_normalize(k['fingerprint'])} ({', '.join(k.get('uids', []))})" for k in keys
    )


def _select_key(scanned: list[dict], fingerprint: str | None, source: str) -> dict:
    """Pick one key from ``scanned``, by fingerprint if given."""
    if fingerprint is not None:
        wanted = _normalize(fingerprint)
        matches = [k for k in scanned if _normalize(k["fingerprint"]) == wanted]
        if not matches:
            found = _describe(scanned) or "no keys"
            raise SigningError(
                f"Key {wanted} is not in {source}. Found: {found}. "
                "Give the full fingerprint, not a short key id."
            )
        return matches[0]
    if len(scanned) != 1:
        found = f" Found: {_describe(scanned)}." if scanned else ""
        raise SigningError(
            f"{source} holds {len(scanned)} public keys; exactly one is "
            f"needed.{found} Choose one by its full fingerprint."
        )
    return scanned[0]


def _extract_public_key(key_file: Path, fingerprint: str, source: str) -> str:
    """Export only ``fingerprint``'s public key from ``key_file``.

    The file is imported into a throwaway keyring, so other keys it
    may hold never reach the 3W keyring.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        staging = _make_gpg(Path(tmp))
        staging.import_keys(key_file.read_text())
        public_key = staging.export_keys(fingerprint)
    if not public_key:
        raise SigningError(f"Could not read key {fingerprint} from {source}.")
    return public_key


def trust_key(
    key_file: str | Path,
    *,
    fingerprint: str | None = None,
    confirm: bool = True,
    ask: Callable[[str], bool] = _default_confirm,
    source: str | None = None,
) -> str:
    """Import a public key and trust it to sign models.

    Before confirming, check the printed fingerprint against one the
    author published through another channel (README, release notes,
    profile page). A key file that travels with the model proves
    nothing by itself.

    Args:
        key_file: Path to an ASCII-armored public key file.
        fingerprint: Full fingerprint of the key to trust. Required
            when the file holds several keys; otherwise, if given, it
            must match the key in the file.
        confirm: Ask before trusting. Set to False in scripts only.
        ask: Callback returning True if the user accepts the key.
        source: Where the key came from, shown in messages instead of
            ``key_file`` (e.g. the URL a temporary file was downloaded
            from).

    Returns:
        The trusted fingerprint.

    Raises:
        SigningError: If the key cannot be found, the file holds
            several keys and no fingerprint is given, or the user
            declines.
    """
    key_file = Path(key_file)
    source = source or str(key_file)
    gpg = _gpg()
    info = _select_key(gpg.scan_keys(str(key_file)), fingerprint, source)
    chosen = _normalize(info["fingerprint"])
    uids = ", ".join(info.get("uids", [])) or "<no user id>"

    if confirm:
        prompt = (
            f"Key: {uids}\nFingerprint: {format_fingerprint(chosen)}\n"
            "Trust this key to sign 3W models? [y/N] "
        )
        if not ask(prompt):
            raise SigningError(f"Key {chosen} was not trusted.")

    result = gpg.import_keys(_extract_public_key(key_file, chosen, source))
    imported = {_normalize(fpr) for fpr in result.fingerprints if fpr}
    if chosen not in imported:
        raise SigningError(f"Failed to import key {chosen}: {result.results}")

    _add_trusted(chosen)
    logger.info("Trusted signing key %s (%s)", chosen, uids)
    return chosen


def fetch_key(url: str, *, timeout: float = 10) -> str:
    """Download an ASCII-armored public key, e.g. ``github.com/<user>.gpg``.

    Downloading a key proves nothing about who owns it: pass the
    result to :func:`trust_key` and compare fingerprints as usual.

    Args:
        url: HTTPS URL of the key.
        timeout: Seconds to wait for the server.

    Returns:
        The key file contents.

    Raises:
        SigningError: If the URL is not HTTPS, the download fails, or
            the response is larger than 1 MiB.
    """
    if not url.lower().startswith("https://"):
        raise SigningError(f"Refusing to fetch a key over plain HTTP: {url}")
    try:
        with requests.get(url, timeout=timeout, stream=True) as response:
            response.raise_for_status()
            if not response.url.lower().startswith("https://"):
                raise SigningError(f"{url} redirected to a non-HTTPS URL.")
            data = b""
            for chunk in response.iter_content(chunk_size=65536):
                data += chunk
                if len(data) > MAX_KEY_DOWNLOAD_BYTES:
                    raise SigningError(f"Key at {url} is larger than 1 MiB.")
    except requests.RequestException as exc:
        raise SigningError(f"Could not download {url}: {exc}") from exc
    return data.decode("utf-8", errors="replace")


def key_uids() -> dict[str, str]:
    """Map each public key in the 3W keyring to its user ids.

    Returns:
        ``{fingerprint: "uid1, uid2"}``.
    """
    return {
        _normalize(k["fingerprint"]): ", ".join(k.get("uids", []))
        for k in _gpg().list_keys()
    }


def _secret_fingerprints(gpg: gnupg.GPG, key: str | None = None) -> list[str]:
    keys = gpg.list_keys(secret=True, keys=key) if key else gpg.list_keys(secret=True)
    return [_normalize(k["fingerprint"]) for k in keys]


def set_signing_key(key: str) -> str:
    """Choose the secret key used to sign models.

    Args:
        key: Fingerprint or user id of a secret key in the 3W keyring.

    Returns:
        Fingerprint of the chosen key.

    Raises:
        SigningError: If no single secret key matches ``key``.
    """
    matches = _secret_fingerprints(_gpg(), key)
    if len(matches) != 1:
        raise SigningError(
            f"{key!r} matches {len(matches)} secret keys in {gnupg_home()}; "
            "give the full fingerprint of exactly one."
        )
    _signing_key_file().write_text(matches[0] + "\n")
    return matches[0]


def generate_signing_key(
    name: str,
    email: str,
    passphrase: str | None = None,
    expire_date: str = "0",
) -> str:
    """Create an ed25519 signing key in the 3W keyring.

    The new key becomes the signing key and is added to the
    trusted-fingerprint file, so models signed with it load on this
    machine. Publish its fingerprint so others can check it before
    calling :func:`trust_key`.

    Args:
        name: Real name for the key's user id.
        email: Email for the key's user id.
        passphrase: Passphrase protecting the key. None means no
            passphrase.
        expire_date: gpg expiry spec, e.g. ``"2y"``. ``"0"`` never
            expires.

    Returns:
        Fingerprint of the new key.

    Raises:
        SigningError: If gpg fails to create the key.
    """
    gpg = _gpg()
    params: dict[str, str | bool] = {
        "key_type": "EDDSA",
        "key_curve": "ed25519",
        "key_usage": "sign",
        "name_real": name,
        "name_email": email,
        "expire_date": expire_date,
    }
    if passphrase is None:
        params["no_protection"] = True
    else:
        params["passphrase"] = passphrase
    result = gpg.gen_key(gpg.gen_key_input(**params))
    if not result.fingerprint:
        raise SigningError(f"gpg failed to create a key: {result.stderr}")
    fingerprint = _normalize(result.fingerprint)
    _add_trusted(fingerprint)
    set_signing_key(fingerprint)
    logger.info("Created signing key %s", fingerprint)
    return fingerprint


def import_secret_key(key_file: str | Path) -> str:
    """Import an existing secret key and use it to sign models.

    The key is added to the trusted-fingerprint file and becomes the
    signing key.

    Args:
        key_file: ASCII-armored secret key holding exactly one key,
            e.g. from ``gpg --export-secret-keys --armor <fpr>``.

    Returns:
        Fingerprint of the imported key.

    Raises:
        SigningError: If the file does not hold exactly one secret key
            or gpg cannot import it.
    """
    key_file = Path(key_file)
    gpg = _gpg()
    scanned = gpg.scan_keys(str(key_file))
    if len(scanned) != 1 or scanned[0].get("type") != "sec":
        raise SigningError(f"{key_file} must contain exactly one secret key.")
    fingerprint = _normalize(scanned[0]["fingerprint"])

    gpg.import_keys(key_file.read_text())
    if fingerprint not in _secret_fingerprints(gpg, fingerprint):
        raise SigningError(
            f"gpg could not import the secret key {fingerprint}. If it has "
            f"a passphrase, import it with `gpg --homedir {gnupg_home()} "
            f"--import {key_file}`, then run `threew-keys use {fingerprint}`."
        )
    _add_trusted(fingerprint)
    set_signing_key(fingerprint)
    logger.info("Imported signing key %s", fingerprint)
    return fingerprint


def signing_key(key: str | None = None) -> str:
    """Return the fingerprint of the key used to sign.

    Resolution order: ``key``, then ``$THREEW_HOME/signing_key``, then
    the only secret key in the 3W keyring.

    Args:
        key: Fingerprint or user id to use instead of the default.

    Returns:
        Fingerprint of the signing key.

    Raises:
        SigningError: If no key is found, or several exist and none
            was chosen.
    """
    gpg = _gpg()
    home = gnupg_home()
    if key:
        matches = _secret_fingerprints(gpg, key)
        if not matches:
            raise SigningError(f"Signing key {key!r} not found in {home}.")
        return matches[0]

    key_file = _signing_key_file()
    if key_file.exists():
        chosen = _normalize(key_file.read_text().strip())
        if chosen not in _secret_fingerprints(gpg):
            raise SigningError(
                f"Signing key {chosen} (from {key_file}) is not in {home}. "
                "Choose another with `threew-keys use <fingerprint>`."
            )
        return chosen

    secret = _secret_fingerprints(gpg)
    if not secret:
        raise SigningError(
            f"No secret key in {home}. Create one with `threew-keys "
            "generate` (or generate_signing_key(name, email)), import "
            "yours with `threew-keys import-secret secret.asc`, or pass "
            "sign=False to save without a signature."
        )
    if len(secret) > 1:
        raise SigningError(
            f"Several secret keys in {home}: {', '.join(secret)}. Choose "
            "one with `threew-keys use <fingerprint>`."
        )
    return secret[0]


def export_public_key(key: str | None = None) -> tuple[str, str]:
    """Export the signing key's public part, to share it.

    Args:
        key: Fingerprint or user id; defaults to :func:`signing_key`.

    Returns:
        ``(fingerprint, ascii_armored_public_key)``.

    Raises:
        SigningError: If no signing key is available.
    """
    fingerprint = signing_key(key)
    return fingerprint, _gpg().export_keys(fingerprint)


def sign_file(path: str | Path, key: str | None = None) -> Path:
    """Write a detached signature next to a file.

    Only ``<path>.sig`` is written. Share your public key separately
    with :func:`export_public_key` (``threew-keys export``).

    Args:
        path: File to sign.
        key: Fingerprint or uid of the secret key. Defaults to
            :func:`signing_key`.

    Returns:
        Path of the detached signature.

    Raises:
        SigningError: If no key is available or gpg fails.
    """
    path = Path(path)
    gpg = _gpg()
    fingerprint = signing_key(key)
    sig_path = signature_path(path)

    result = gpg.sign_file(
        str(path),
        keyid=fingerprint,
        detach=True,
        clearsign=False,
        output=str(sig_path),
    )
    if result.status != "signature created" or not sig_path.exists():
        raise SigningError(f"gpg failed to sign {path}: {result.stderr}")

    logger.info("Signed %s with key %s", path, fingerprint)
    return sig_path


def _check_signature(data: bytes, path: Path) -> str:
    """Verify ``data`` against the signature stored next to ``path``."""
    sig_path = signature_path(path)
    if not sig_path.exists():
        raise SignatureError(
            f"No signature found for {path} (expected {sig_path}). "
            "Pass verify_signature=False only if you trust where it came from."
        )

    gpg = _gpg()
    verified = gpg.verify_data(str(sig_path), data)
    trust_hint = (
        "If you trust the author, get their public key from a source "
        "they control and check its fingerprint, e.g. `threew-keys "
        "trust --url https://github.com/<user>.gpg --fingerprint <FPR>` "
        "or `threew-keys trust <their-key.asc>`."
    )

    if verified.status == "no public key" and verified.key_id:
        raise UntrustedSignerError(
            f"{path} is signed by unknown key {verified.key_id}. {trust_hint}",
            fingerprint=verified.key_id,
        )
    if not verified.valid or verified.key_status is not None:
        reason = verified.key_status or verified.status or "invalid signature"
        raise SignatureError(f"Signature check failed for {path}: {reason}.")
    if len(verified.sig_info) != 1:
        raise SignatureError(
            f"{sig_path} must contain exactly one signature, "
            f"found {len(verified.sig_info)}."
        )

    fingerprint = _normalize(verified.pubkey_fingerprint or verified.fingerprint)
    if fingerprint not in list_trusted_keys():
        raise UntrustedSignerError(
            f"{path} is signed by {fingerprint} ({verified.username}), "
            f"which is not trusted. {trust_hint}",
            fingerprint=fingerprint,
        )
    return fingerprint


def verify_file(path: str | Path) -> str:
    """Check that a file is signed by a trusted key.

    Args:
        path: Signed file. The signature must be at ``<path>.sig``.

    Returns:
        Fingerprint of the signer.

    Raises:
        FileNotFoundError: If ``path`` does not exist.
        SignatureError: If the signature is missing or invalid.
        UntrustedSignerError: If the signer is not trusted.
    """
    path = Path(path)
    return _check_signature(path.read_bytes(), path)


def read_verified(path: str | Path, *, verify_signature: bool = True) -> bytes:
    """Read a file's bytes after verifying its signature.

    Loaders should unpickle the returned bytes rather than reopening
    the file, so the file cannot change between check and load.

    Args:
        path: File to read.
        verify_signature: Check the signature first. If False, skip
            the check and log a warning.

    Returns:
        The file contents.

    Raises:
        FileNotFoundError: If ``path`` does not exist.
        SignatureError: If verification fails.
    """
    path = Path(path)
    data = path.read_bytes()
    if not verify_signature:
        logger.warning(
            "Loading %s without signature verification (verify_signature=False)", path
        )
        return data
    _check_signature(data, path)
    return data
