"""``threew-keys``: manage the keys that sign and verify 3W models.

Run ``threew-keys --help`` (or ``python -m ThreeWToolkit.keys_cli``)
for the list of commands. Everything here is a thin wrapper over
:mod:`ThreeWToolkit.signing`; keys live in ``$THREEW_HOME`` (default
``~/.3w``).
"""

import argparse
import getpass
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import signing
from .signing import SigningError, format_fingerprint

Handler = Callable[[argparse.Namespace], int]


def _confirm(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _publish_hint(fingerprint: str) -> str:
    return (
        f"Fingerprint: {format_fingerprint(fingerprint)}\n"
        "Publish this fingerprint where people already trust you "
        "(README, release notes, profile page)."
    )


def _cmd_generate(args: argparse.Namespace) -> int:
    passphrase = None
    if args.passphrase:
        passphrase = getpass.getpass("Passphrase: ")
        if passphrase != getpass.getpass("Repeat passphrase: "):
            raise SigningError("Passphrases do not match.")
        if not passphrase:
            raise SigningError("Empty passphrase; omit --passphrase instead.")
    fingerprint = signing.generate_signing_key(
        args.name, args.email, passphrase=passphrase, expire_date=args.expire
    )
    print(f"Created signing key in {signing.gnupg_home()}")
    print(_publish_hint(fingerprint))
    return 0


def _cmd_import_secret(args: argparse.Namespace) -> int:
    fingerprint = signing.import_secret_key(args.file)
    print("Imported signing key.")
    print(_publish_hint(fingerprint))
    return 0


def _cmd_use(args: argparse.Namespace) -> int:
    fingerprint = signing.set_signing_key(args.key)
    print(f"Signing with {format_fingerprint(fingerprint)}")
    return 0


def _trust(args: argparse.Namespace, key_file: Path, source: str) -> str:
    return signing.trust_key(
        key_file,
        fingerprint=args.fingerprint,
        confirm=not args.yes,
        ask=_confirm,
        source=source,
    )


def _cmd_trust(args: argparse.Namespace) -> int:
    if args.url:
        text = signing.fetch_key(args.url)
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "downloaded.asc"
            key_file.write_text(text)
            fingerprint = _trust(args, key_file, args.url)
    else:
        fingerprint = _trust(args, Path(args.file), args.file)
    print(f"Trusted {format_fingerprint(fingerprint)}")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    trusted = signing.list_trusted_keys()
    try:
        current = signing.signing_key()
    except SigningError:
        current = None
    if not trusted:
        print(f"No trusted keys in {signing.threew_home()}.")
        return 0
    uids = signing.key_uids()
    for fingerprint in trusted:
        marker = "*" if fingerprint == current else " "
        uid = uids.get(fingerprint, "<not in keyring>")
        print(f"{marker} {format_fingerprint(fingerprint)}  {uid}")
    if current:
        print("\n* signing key")
    return 0


def _cmd_untrust(args: argparse.Namespace) -> int:
    fingerprint = signing.normalize_fingerprint(args.fingerprint)
    if fingerprint not in signing.list_trusted_keys():
        raise SigningError(f"{fingerprint} is not in the trusted list.")
    signing.untrust_key(fingerprint)
    print(f"Untrusted {format_fingerprint(fingerprint)}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    status = 0
    for name in args.files:
        try:
            fingerprint = signing.verify_file(name)
        except (SigningError, FileNotFoundError) as exc:
            print(f"FAIL {name}: {exc}", file=sys.stderr)
            status = 1
        else:
            print(f"OK   {name}  {format_fingerprint(fingerprint)}")
    return status


def _cmd_export(args: argparse.Namespace) -> int:
    fingerprint, public_key = signing.export_public_key(args.key)
    if args.output:
        Path(args.output).write_text(public_key)
        print(f"Wrote {args.output}")
        print(_publish_hint(fingerprint))
    else:
        print(f"# Fingerprint: {format_fingerprint(fingerprint)}", file=sys.stderr)
        print(public_key, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the ``threew-keys`` argument parser.

    Returns:
        Parser whose subcommands set ``handler`` on the namespace.
    """
    parser = argparse.ArgumentParser(
        prog="threew-keys",
        description=(
            "Manage the keys that sign and verify 3W models. Keys live in "
            "$THREEW_HOME (default ~/.3w), separate from ~/.gnupg."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler: Handler, help_text: str) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=help_text, description=help_text)
        command.set_defaults(handler=handler)
        return command

    gen = add("generate", _cmd_generate, "Create a signing key.")
    gen.add_argument("--name", required=True, help="Real name for the key.")
    gen.add_argument("--email", required=True, help="Email for the key.")
    gen.add_argument("--expire", default="0", help="Expiry, e.g. 2y. Default: never.")
    gen.add_argument(
        "--passphrase",
        action="store_true",
        help="Protect the key with a passphrase (asked interactively).",
    )

    imp = add("import-secret", _cmd_import_secret, "Sign with an existing secret key.")
    imp.add_argument(
        "file", help="Armored secret key (gpg --export-secret-keys --armor)."
    )

    use = add("use", _cmd_use, "Choose which secret key signs models.")
    use.add_argument("key", help="Fingerprint of a secret key in the keyring.")

    trust = add(
        "trust",
        _cmd_trust,
        "Trust a public key to sign models. Always compare the fingerprint "
        "shown with one the author published; a key file or URL alone "
        "proves nothing.",
    )
    source = trust.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "file",
        nargs="?",
        help="Public key file, e.g. alice.asc from `threew-keys export`.",
    )
    source.add_argument(
        "--url", help="HTTPS URL of a key, e.g. https://github.com/<user>.gpg."
    )
    trust.add_argument(
        "--fingerprint",
        help="Full fingerprint of the key to trust (needed if the source "
        "holds several keys).",
    )
    trust.add_argument(
        "-y", "--yes", action="store_true", help="Do not ask for confirmation."
    )

    add("list", _cmd_list, "List trusted keys.")

    untrust = add("untrust", _cmd_untrust, "Stop trusting a key.")
    untrust.add_argument("fingerprint", help="Fingerprint to remove.")

    verify = add("verify", _cmd_verify, "Check signatures without loading the files.")
    verify.add_argument("files", nargs="+", help="Signed files, e.g. model.pkl.")

    export = add("export", _cmd_export, "Print your public key to share it.")
    export.add_argument("--key", help="Key to export. Default: the signing key.")
    export.add_argument("-o", "--output", help="Write the key to this file.")

    return parser


def main(argv: list[str] | None = None) -> int:
    """Run ``threew-keys``.

    Args:
        argv: Arguments without the program name. Defaults to
            ``sys.argv[1:]``.

    Returns:
        Exit status: 0 on success, 1 on a signing error, 2 on usage
        errors.
    """
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except SigningError as exc:
        print(f"threew-keys: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
