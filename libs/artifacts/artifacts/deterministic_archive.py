"""Capability: build a zip whose bytes depend only on its contents, so the same sources always
produce the same artifact.

Design problem:
    An artifact that is committed, hashed, signed, attested or compared across environments has to be
    reproducible: build it twice from identical sources and get identical bytes. A zip built the
    obvious way never is, and every cause is invisible in the extracted output -- the files come out
    the same, so nothing looks wrong until two builds disagree and nobody can say why.

    The sources of difference, all of them metadata rather than content:

    - **Modification times.** Baked into every entry. A fresh checkout gives every file today's
      timestamp, so the digest changes on every machine and every day. Zip's epoch starts at 1980, so
      a fixed date has to be a valid one -- a common attempt at "zero" is out of range.
    - **Entry order.** Directory iteration order is filesystem- and platform-dependent. The archive
      is a sequence, so a different order is a different file.
    - **Compression.** A compression *level* is not part of the format's contract between versions, so
      the same level can emit different bytes from a different zlib build. Storing without
      compression removes the variable entirely, and for a small deploy bundle costs nothing worth
      having.
    - **Permissions and the creating system.** Written from whatever the build host happens to be, so
      the same sources zipped on Windows and on Linux differ -- and a bundle whose files arrive
      without an executable bit, or with the wrong `create_system`, is also one that may not run
      where it is unpacked.
    - **Path separators.** A backslash in a zip entry name is not a directory separator; it is part of
      the name. A bundle built on Windows unpacks as files called `deploy\\app.py` on Linux.
    - **Line endings.** A checkout with CRLF translation produces different bytes for the same commit,
      so text entries are normalised to LF. Only the entries the caller names as text: rewriting the
      bytes of an image or a nested archive corrupts it, and a default that guesses is a default that
      corrupts (b1 D12).

    None of this is exotic; it is just six things that all have to be pinned at once, which is why it
    belongs in one place with the reasons written down rather than being rediscovered per project.

Shape:
    ZIP_EPOCH                                     -- (1980, 1, 1, 0, 0, 0)
    MODE_FILE / MODE_EXECUTABLE
    build(entries, *, executable=(), text=()) -> bytes     -- entries: {name: bytes}

    To hash an archive, use `ground_rules.bytes_digest`: the question a reproducible build answers is
    whether the *artifact* is identical, including its metadata, since that is what gets signed and
    shipped, so the digest is over the archive bytes.

Deliberately not:
    - It does not touch the filesystem. Reading the sources and writing the output are the caller's,
      which is also what lets the `--check` comparison happen entirely in memory.
    - It does not hash. `ground_rules.bytes_digest` is the one rule for that.
    - It does not compare against a committed copy. `generated_artifact` already does that, and
      keeping the two apart means a check mode cannot accidentally write.
    - It does not sign or attest. Reproducibility is the precondition for those, not the same job.
    - It does not compress. That is the point, not an omission; a caller that needs compression for
      size has to accept that byte-identity then depends on the zlib build and should hash the
      contents rather than the container.
    - It does not handle directories as entries. Explicit directory entries are another ordering and
      permission variable, and no unpacker needs them.

Evidence:
    Failure class 3 (an artifact that cannot be shown to be what it claims). Drawn from a deploy-bundle
    builder whose zip "is reproducible: same sources give the same bytes" -- stored without
    compression, entries at the zip root with forward slashes and LF line endings, carrying fixed Unix
    0644 permissions -- paired with a `--check` mode that fails when the committed bundle is stale.
"""
from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping
from typing import Dict, Iterable

from ground_rules.errors import InputError
from ground_rules.require import require_sequence_not_str

__all__ = ["ZIP_EPOCH", "MODE_FILE", "MODE_EXECUTABLE", "UNIX_SYSTEM", "build"]

#: The earliest timestamp the zip format can represent. A fixed date is required and this is the
#: conventional one; "zero" is not representable and raises.
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)

#: Unix 0644 and 0755 in the high half of external_attr, where zip keeps them.
MODE_FILE = 0o100644 << 16
MODE_EXECUTABLE = 0o100755 << 16

#: create_system 3 = Unix. Pinned so a build on another platform produces the same header.
UNIX_SYSTEM = 3


def _names(value: object, what: str, entries: Mapping) -> set:
    """The names in `value`, each of which must be an entry."""
    names = require_sequence_not_str(value, what=what)
    for name in names:
        if not isinstance(name, str):
            raise InputError(f"{what} must be entry names, not {type(name).__name__}")
    unknown = sorted(set(names) - set(entries))
    if unknown:
        raise InputError(f"{what} not among the entries: {', '.join(unknown)}")
    return set(names)


def build(
    entries: Mapping[str, bytes],
    *,
    executable: Iterable[str] = (),
    text: Iterable[str] = (),
) -> bytes:
    """A zip of `entries` ({name: bytes}) whose bytes depend only on the names and contents.

    Entries are written in sorted name order, stored uncompressed, stamped with ZIP_EPOCH, and given
    Unix permissions and `create_system`. Names in `executable` get mode 0755; everything else 0644.

    Names in `text` have CRLF and lone CR converted to LF, which is what makes their bytes stable
    across checkouts with different line-ending translation. Every other entry is stored exactly as
    given, so an image or a nested archive is never rewritten. A name in `text` or `executable` that
    is not an entry is an error, because a typo there would silently leave a file unnormalised.

    Raises InputError for a name containing a backslash, an absolute name, or one with a `..`
    segment: a backslash is part of the name rather than a separator, and the other two unpack
    outside the destination. Content that is not bytes is also an InputError.
    """
    if not isinstance(entries, Mapping):
        raise InputError(f"entries must be a mapping of name to bytes, not {type(entries).__name__}")
    normalised = _names(text, "text names", entries)
    executable_names = _names(executable, "executable names", entries)

    prepared: Dict[str, bytes] = {}
    for name, content in entries.items():
        _check_name(name)
        if not isinstance(content, (bytes, bytearray)):
            raise InputError(
                f"{name}: entry content must be bytes, not {type(content).__name__}; "
                "encoding at the boundary keeps the encoding out of the digest by accident"
            )
        data = bytes(content)
        if name in normalised:
            data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        prepared[name] = data

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(prepared):
            info = zipfile.ZipInfo(name, date_time=ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = UNIX_SYSTEM
            info.external_attr = MODE_EXECUTABLE if name in executable_names else MODE_FILE
            archive.writestr(info, prepared[name])
    return buffer.getvalue()


def _check_name(name: object) -> None:
    if not isinstance(name, str):
        raise InputError(f"an entry name must be a string, not {type(name).__name__}")
    if not name:
        raise InputError("an entry name must not be empty")
    if "\\" in name:
        raise InputError(
            f"{name!r}: a backslash is part of a zip entry name, not a separator; it unpacks as a "
            "file with a backslash in its name. Use forward slashes."
        )
    if name.startswith("/"):
        raise InputError(f"{name!r}: an absolute entry name unpacks outside the destination")
    if any(part == ".." for part in name.split("/")):
        raise InputError(f"{name!r}: a '..' segment unpacks outside the destination")
