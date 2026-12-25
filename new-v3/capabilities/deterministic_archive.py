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
      so text entries are normalised to LF.

    None of this is exotic; it is just six things that all have to be pinned at once, which is why it
    belongs in one place with the reasons written down rather than being rediscovered per project.

Shape:
    ZIP_EPOCH                                     -- (1980, 1, 1, 0, 0, 0)
    MODE_FILE / MODE_EXECUTABLE
    build(entries, *, executable=()) -> bytes     -- entries: {name: bytes}
    digest(data) -> str

Deliberately not:
    - It does not touch the filesystem. Reading the sources and writing the output are the caller's,
      which is also what lets the `--check` comparison happen entirely in memory.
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

import hashlib
import io
import zipfile
from typing import Dict, Iterable, Mapping

__all__ = ["ZIP_EPOCH", "MODE_FILE", "MODE_EXECUTABLE", "UNIX_SYSTEM", "build", "digest"]

#: The earliest timestamp the zip format can represent. A fixed date is required and this is the
#: conventional one; "zero" is not representable and raises.
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)

#: Unix 0644 and 0755 in the high half of external_attr, where zip keeps them.
MODE_FILE = 0o100644 << 16
MODE_EXECUTABLE = 0o100755 << 16

#: create_system 3 = Unix. Pinned so a build on another platform produces the same header.
UNIX_SYSTEM = 3


def build(
    entries: Mapping[str, bytes],
    *,
    executable: Iterable[str] = (),
    normalise_newlines: bool = True,
) -> bytes:
    """A zip of `entries` ({name: bytes}) whose bytes depend only on the names and contents.

    Entries are written in sorted name order, stored uncompressed, stamped with ZIP_EPOCH, and given
    Unix permissions and `create_system`. Names in `executable` get mode 0755; everything else 0644.

    `normalise_newlines` converts CRLF and lone CR to LF in every entry, which is what makes the
    output stable across checkouts with different line-ending translation. Set it False when any
    entry is genuinely binary -- an image, an archive, a compiled object -- since rewriting bytes
    inside one corrupts it.

    Raises ValueError for a name containing a backslash, an absolute name, or one with a `..`
    segment: a backslash is part of the name rather than a separator, and the other two unpack
    outside the destination.
    """
    prepared: Dict[str, bytes] = {}
    for name, content in entries.items():
        _check_name(name)
        if not isinstance(content, (bytes, bytearray)):
            raise TypeError(
                f"{name}: entry content must be bytes, not {type(content).__name__}; "
                "encoding at the boundary keeps the encoding out of the digest by accident"
            )
        data = bytes(content)
        if normalise_newlines:
            data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        prepared[name] = data

    executable_names = set(executable)
    unknown = sorted(executable_names - set(prepared))
    if unknown:
        raise ValueError(f"executable names not among the entries: {', '.join(unknown)}")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(prepared):
            info = zipfile.ZipInfo(name, date_time=ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = UNIX_SYSTEM
            info.external_attr = MODE_EXECUTABLE if name in executable_names else MODE_FILE
            archive.writestr(info, prepared[name])
    return buffer.getvalue()


def digest(data: bytes) -> str:
    """The sha256 of the archive, for a manifest or a staleness check.

    Over the archive bytes rather than the contents, deliberately: the question a reproducible build
    answers is whether the *artifact* is identical, including its metadata, since that is what gets
    signed and shipped.
    """
    return hashlib.sha256(data).hexdigest()


def _check_name(name: str) -> None:
    if not name:
        raise ValueError("an entry name must not be empty")
    if "\\" in name:
        raise ValueError(
            f"{name!r}: a backslash is part of a zip entry name, not a separator; it unpacks as a "
            "file with a backslash in its name. Use forward slashes."
        )
    if name.startswith("/"):
        raise ValueError(f"{name!r}: an absolute entry name unpacks outside the destination")
    if any(part == ".." for part in name.split("/")):
        raise ValueError(f"{name!r}: a '..' segment unpacks outside the destination")
