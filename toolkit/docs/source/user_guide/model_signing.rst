=============================
Signing and Sharing Models
=============================

Saved models and transforms are pickles, and loading a pickle can run
arbitrary code. ThreeWToolkit therefore signs every file it saves with
`GnuPG <https://gnupg.org>`_ and verifies the signature before loading.
The ``gpg`` command must be installed.

What gets written
=================

Saving ``model.pkl`` (with ``model.save``, ``ModelRecorder.save_model``,
``ModelRecorder.save_transform`` or a pipeline with ``save_results=True``)
also writes:

* ``model.pkl.sig``: a detached signature over the file's bytes.

The signer's public key is **not** bundled with the model. Anyone who can
replace the model could replace a bundled key too, so authors share their
key separately (see `Publishing models`_), and trust comes only from your
own 3W keyring.

Configuration
=============

ThreeWToolkit keeps its keys in its own folder, separate from your
personal ``~/.gnupg``:

.. code-block:: text

   ~/.3w/
     gnupg/                 # 3W keyring (mode 0700)
     trusted_fingerprints   # trusted authors, one per line
     signing_key            # fingerprint of the key you sign with

The only setting is the ``THREEW_HOME`` environment variable, which moves
this folder (default ``~/.3w``). A key is trusted only if its fingerprint
is in ``trusted_fingerprints``; trust settings in gpg itself are ignored.

Keys are managed with the ``threew-keys`` command, installed with the
package (``python -m ThreeWToolkit.keys_cli`` works too). Run
``threew-keys --help`` for every option.

.. list-table::
   :header-rows: 1

   * - Command
     - Purpose
   * - ``threew-keys generate --name N --email E``
     - create your signing key (``--passphrase`` to protect it)
   * - ``threew-keys import-secret secret.asc``
     - sign with a key you already have
   * - ``threew-keys use FINGERPRINT``
     - choose the signing key when you have several
   * - ``threew-keys export [-o alice.asc]``
     - print your public key and fingerprint to share
   * - ``threew-keys trust alice.asc``
     - trust someone's key (also ``--url URL``)
   * - ``threew-keys list`` / ``untrust FINGERPRINT``
     - review or revoke trust
   * - ``threew-keys verify model.pkl ...``
     - check signatures without loading anything

Every command is a thin wrapper over ``ThreeWToolkit.signing``
(``generate_signing_key``, ``import_secret_key``, ``set_signing_key``,
``export_public_key``, ``trust_key``, ``list_trusted_keys``,
``untrust_key``, ``verify_file``), for use from Python.

Publishing models
=================

Create a signing key once:

.. code-block:: bash

   threew-keys generate --name "Alice" --email alice@example.com

It prints the key's fingerprint. Share that fingerprint where people
already trust you (README, release notes, profile page). To reuse a key
you already have, export it with
``gpg --export-secret-keys --armor FINGERPRINT > secret.asc`` and run
``threew-keys import-secret secret.asc``. Prefer a dedicated key over the
one you use for email or commits: anything it signs can run code on the
machines that trust it.

From then on, saving signs automatically. Pass ``sign=False`` (or
``sign_results=False`` in ``PipelineConfig``) to skip it.

Share your public key once, through a channel you control, so people can
trust it:

* **GitHub account** (recommended): paste the output of
  ``threew-keys export`` under *Settings → SSH and GPG keys → New GPG
  key*. GitHub then serves it at ``https://github.com/<user>.gpg``.
* **Key file**: ``threew-keys export -o alice.asc`` and publish
  ``alice.asc`` in your repository or website.

Publish ``model.pkl`` and ``model.pkl.sig`` together, for example as
assets of a GitHub release, with your fingerprint and the trust command
in the README or release notes.

Using someone else's models
===========================

Loading a model from an unknown author raises ``UntrustedSignerError``.
Get the author's public key from where they published it and trust it
once:

.. code-block:: bash

   threew-keys trust alice.asc

The command shows the key's fingerprint and asks for confirmation.
Compare it with the one the author published. The error also shows the
key id of the signer, which is the last 16 characters of its fingerprint.

Every later model signed with that key loads normally, until the key
expires or is revoked. ``threew-keys list`` shows who you trust and
``threew-keys untrust FINGERPRINT`` removes a key.

Trusting a key from GitHub
--------------------------

GitHub serves every GPG key a user added to their account at
``https://github.com/<user>.gpg``:

.. code-block:: bash

   threew-keys trust --url https://github.com/alice.gpg --fingerprint FINGERPRINT

If that address holds several keys, ``--fingerprint`` picks one, and only
that key is imported. Someone who can tamper with a repository or release
cannot change these keys without taking over the author's account. Besides
any key the author added for 3W, the list usually holds their personal
commit-signing keys: trust only the one they announced for models.

In CI
-----

Commit the author's public key and trust it without a prompt, pinning
its fingerprint:

.. code-block:: bash

   threew-keys trust keys/alice.asc --fingerprint FINGERPRINT --yes

Loading without verification
============================

A file that is unsigned, tampered with, or signed by an untrusted key
raises ``SignatureError`` before anything is unpickled. For files you
trust anyway, such as checkpoints saved before signing was added, pass
``verify_signature=False``:

.. code-block:: python

   from ThreeWToolkit.utils import ModelRecorder

   model = ModelRecorder.load_model("old_model.pkl", verify_signature=False)

See the ``15_model_signing_examples`` notebook for a complete walkthrough.
