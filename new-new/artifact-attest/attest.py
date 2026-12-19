#!/usr/bin/env python3
"""attest.py - build a byte-for-byte reproducible release archive with checksums, SBOM and provenance.

Answers "is this artifact exactly what that commit produces, and can anyone prove it later?". The
archive is deterministic (sorted entries, fixed mtime, uid/gid 0, normalized modes, gzip mtime 0), so
two builds of the same commit are identical bytes; SHA256SUMS, a CycloneDX SBOM and a provenance
record travel beside it; `verify` re-hashes; `rebuild-check` builds twice and compares.

Usage:
    python attest.py build --src <dir> --out dist/<name>.tar.gz|.zip [--exclude GLOB ...] [--sign-key KEY]
    python attest.py verify --dir dist [--src <dir>] [--allowed-signers FILE --identity ID]
    python attest.py rebuild-check --src <dir> [--format tar.gz|zip]
    python attest.py sign --file dist/SHA256SUMS --key ~/.ssh/release_ed25519
    python attest.py verify-sig --file dist/SHA256SUMS --allowed-signers FILE --identity ID

Inputs:
    --src              folder to package (.git, __pycache__, *.pyc and the output folder are excluded)
    --out              archive path; the suffix chooses the format (.tar.gz / .tgz / .zip)
    --exclude          extra fnmatch patterns on the relative path (repeatable)
    SOURCE_DATE_EPOCH  fixed mtime for every entry; else the git commit time of HEAD in --src; else
                       315532800 (1980-01-01, the zip minimum)
    --sign-key         OpenSSH private key; signs SHA256SUMS with `ssh-keygen -Y sign` (namespace
                       "file"). Skipped with a message when ssh-keygen is not available.

Outputs (beside the archive):
    SHA256SUMS         "<sha256>  <file>" for the archive, sbom.cdx.json and provenance.json
    sbom.cdx.json      minimal CycloneDX 1.5 from requirements*.txt / package-lock.json found in --src
    provenance.json    commit, tree hash, dirty flag, builder, source_date_epoch, input file hashes, argv
    SHA256SUMS.sig     only when signing

Exit codes: 0 ok, 1 mismatch / not reproducible / bad signature, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

DEFAULT_EXCLUDES = [".git", ".git/*", "*/.git/*", "__pycache__", "*/__pycache__/*", "*.pyc",
                    ".DS_Store", "*/.DS_Store"]
ZIP_MIN_EPOCH = 315532800  # 1980-01-01T00:00:00Z
SUMS, SBOM, PROV = "SHA256SUMS", "sbom.cdx.json", "provenance.json"


# --------------------------------------------------------------------------- helpers
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(src, *args):
    try:
        r = subprocess.run(["git", "-C", src] + list(args), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def git_info(src):
    commit = git(src, "rev-parse", "HEAD")
    if not commit:
        return {"commit": None, "tree": None, "dirty": None, "commit_time": None}
    status = git(src, "status", "--porcelain", "--", ".")
    ct = git(src, "log", "-1", "--format=%ct")
    return {"commit": commit, "tree": git(src, "rev-parse", "HEAD^{tree}"),
            "dirty": bool(status), "commit_time": int(ct) if ct and ct.isdigit() else None}


def source_date_epoch(src):
    sde = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if sde:
        if not sde.isdigit():
            raise ValueError("SOURCE_DATE_EPOCH must be an integer")
        return int(sde), "SOURCE_DATE_EPOCH"
    ct = git_info(src)["commit_time"]
    if ct:
        return ct, "git-commit-time"
    return ZIP_MIN_EPOCH, "default-1980"


def list_inputs(src, excludes, skip_abs=()):
    """Sorted relative POSIX paths of every file under src not excluded."""
    skip_abs = {os.path.normcase(os.path.abspath(p)) for p in skip_abs}
    pats = DEFAULT_EXCLUDES + list(excludes or [])
    out = []
    for d, dirs, files in os.walk(src):
        keep = []
        for x in sorted(dirs):
            full = os.path.join(d, x)
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            if os.path.normcase(os.path.abspath(full)) in skip_abs or any(
                    fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(x, p) for p in pats):
                continue
            keep.append(x)
        dirs[:] = keep
        for f in files:
            full = os.path.join(d, f)
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            if any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(f, p) for p in pats):
                continue
            if os.path.islink(full):
                raise ValueError("symlink not supported in a release archive: %s" % rel)
            out.append(rel)
    return sorted(out)


def is_executable(path):
    """Normalized: 0755 for scripts with a shebang or an exec bit (posix), else 0644."""
    if os.name != "nt" and os.access(path, os.X_OK):
        return True
    try:
        with open(path, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def parent_dirs(files):
    dirs = set()
    for f in files:
        parts = f.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return sorted(dirs)


# --------------------------------------------------------------------------- archive writers
def write_tar_gz(src, files, out, mtime, prefix):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        entries = [(d, True) for d in parent_dirs(files)] + [(f, False) for f in files]
        for rel, is_dir in sorted(entries, key=lambda e: e[0]):
            name = prefix + rel
            ti = tarfile.TarInfo(name)
            ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = mtime, 0, 0, "", ""
            if is_dir:
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(ti)
                continue
            full = os.path.join(src, rel)
            ti.size = os.path.getsize(full)
            ti.mode = 0o755 if is_executable(full) else 0o644
            with open(full, "rb") as fh:
                tar.addfile(ti, fh)
    with open(out, "wb") as fh:
        # filename="" and mtime=0 keep the gzip header free of the build host and time
        with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0, compresslevel=9) as gz:
            gz.write(raw.getvalue())


def write_zip(src, files, out, mtime, prefix):
    stamp = dt.datetime.fromtimestamp(max(mtime, ZIP_MIN_EPOCH), dt.timezone.utc).timetuple()[:6]
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for d in parent_dirs(files):
            zi = zipfile.ZipInfo(prefix + d + "/", stamp)
            zi.external_attr = (0o40755 << 16) | 0x10
            zi.create_system = 3
            zf.writestr(zi, b"")
        for rel in files:
            full = os.path.join(src, rel)
            zi = zipfile.ZipInfo(prefix + rel, stamp)
            zi.external_attr = ((0o100755 if is_executable(full) else 0o100644) << 16)
            zi.create_system = 3  # unix, so modes are honoured and the host OS does not leak in
            zi.compress_type = zipfile.ZIP_DEFLATED
            with open(full, "rb") as fh:
                zf.writestr(zi, fh.read(), compresslevel=9)


def archive_format(out):
    low = out.lower()
    if low.endswith((".tar.gz", ".tgz")):
        return "tar.gz"
    if low.endswith(".zip"):
        return "zip"
    raise ValueError("--out must end in .tar.gz, .tgz or .zip")


def write_archive(src, files, out, mtime, prefix=""):
    if archive_format(out) == "zip":
        write_zip(src, files, out, mtime, prefix)
    else:
        write_tar_gz(src, files, out, mtime, prefix)


# --------------------------------------------------------------------------- minimal SBOM
# Inline copy (not an import) so this module stands alone; full version: ../supply-chain-check/
REQ_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*===?\s*([^\s;,\\]+)")


def sbom_components(src, files):
    comps = []
    for rel in files:
        base = rel.rsplit("/", 1)[-1].lower()
        full = os.path.join(src, rel)
        if re.match(r"^requirements.*\.txt$", base):
            with open(full, encoding="utf-8-sig", errors="replace") as fh:
                for line in fh:
                    m = REQ_LINE.match(line.strip())
                    if m:
                        name = re.sub(r"[-_.]+", "-", m.group(1)).lower()
                        comps.append({"type": "library", "name": m.group(1), "version": m.group(2),
                                      "purl": "pkg:pypi/%s@%s" % (name, m.group(2)), "_src": rel})
        elif base in ("package-lock.json", "npm-shrinkwrap.json"):
            with open(full, encoding="utf-8-sig") as fh:
                data = json.load(fh)
            for key, meta in sorted((data.get("packages") or {}).items()):
                if not key or (meta or {}).get("dev") or (meta or {}).get("link"):
                    continue
                name = meta.get("name") or key.rsplit("node_modules/", 1)[-1]
                ver = meta.get("version")
                p = name.replace("@", "%40", 1) if name.startswith("@") else name
                c = {"type": "library", "name": name, "version": ver,
                     "purl": "pkg:npm/%s@%s" % (p, ver), "_src": rel}
                if meta.get("license") and isinstance(meta["license"], str):
                    c["licenses"] = [{"expression": meta["license"]}]
                comps.append(c)
    seen, out = set(), []
    for c in sorted(comps, key=lambda c: (c["purl"], c["_src"])):
        if c["purl"] in seen:
            continue
        seen.add(c["purl"])
        c["bom-ref"] = c["purl"]
        c["properties"] = [{"name": "stay-ready:source", "value": c.pop("_src")}]
        out.append(c)
    return out


def write_sbom(path, name, version, comps, epoch):
    bom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
           "metadata": {"timestamp": dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "tools": [{"vendor": "stay-ready", "name": "artifact-attest", "version": "0.1.0"}],
                        "component": {"type": "application", "name": name, "version": version}},
           "components": comps}
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(bom, fh, indent=2)
        fh.write("\n")


# --------------------------------------------------------------------------- signing
def have_ssh_keygen():
    return shutil.which("ssh-keygen") is not None


def sign_file(path, key):
    if not have_ssh_keygen():
        print("SKIP signing: ssh-keygen not found on PATH", file=sys.stderr)
        return None
    sig = path + ".sig"
    if os.path.exists(sig):
        os.remove(sig)
    r = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n", "file", path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ssh-keygen sign failed: %s" % r.stderr.strip().splitlines()[-1:])
    return sig


def verify_sig(path, allowed_signers, identity):
    """-> True / False, or None when ssh-keygen is unavailable."""
    if not have_ssh_keygen():
        print("SKIP signature check: ssh-keygen not found on PATH", file=sys.stderr)
        return None
    with open(path, "rb") as fh:
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", allowed_signers, "-I", identity,
                            "-n", "file", "-s", path + ".sig"], stdin=fh, capture_output=True)
    return r.returncode == 0


# --------------------------------------------------------------------------- commands
def build(src, out, excludes=(), argv=None, sign_key=None, quiet=False):
    src = os.path.abspath(src)
    if not os.path.isdir(src):
        raise ValueError("--src %s is not a directory" % src)
    fmt = archive_format(out)
    out = os.path.abspath(out)
    dist = os.path.dirname(out)
    os.makedirs(dist, exist_ok=True)
    files = list_inputs(src, excludes, skip_abs=[dist])
    if not files:
        raise ValueError("no files to package under %s" % src)
    epoch, epoch_src = source_date_epoch(src)
    write_archive(src, files, out, epoch)
    name = os.path.basename(out)
    stem = re.sub(r"(\.tar\.gz|\.tgz|\.zip)$", "", name, flags=re.I)
    gi = git_info(src)
    write_sbom(os.path.join(dist, SBOM), stem, (gi["commit"] or "unversioned")[:12],
               sbom_components(src, files), epoch)
    prov = {
        "schema": "stay-ready/provenance/v1",
        "artifact": {"name": name, "format": fmt, "sha256": sha256_file(out)},
        "source": {"commit": gi["commit"], "tree": gi["tree"], "dirty": gi["dirty"]},
        "source_date_epoch": epoch, "source_date_epoch_from": epoch_src,
        "builder": {"tool": "artifact-attest/attest.py 0.1.0", "python": platform.python_version(),
                    "os": platform.system(), "ci": _ci_name()},
        "inputs": {rel: sha256_file(os.path.join(src, rel)) for rel in files},
        "excludes": list(excludes or []),
        "argv": list(argv) if argv is not None else sys.argv[1:],
    }
    with open(os.path.join(dist, PROV), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(prov, fh, indent=2, sort_keys=True)
        fh.write("\n")
    with open(os.path.join(dist, SUMS), "w", encoding="utf-8", newline="\n") as fh:
        for f in sorted([name, SBOM, PROV]):
            fh.write("%s  %s\n" % (sha256_file(os.path.join(dist, f)), f))
    if sign_key:
        sig = sign_file(os.path.join(dist, SUMS), sign_key)
        if sig and not quiet:
            print("signed %s" % sig)
    if gi["dirty"] and not quiet:
        print("WARNING: working tree is dirty - provenance records dirty=true", file=sys.stderr)
    if not quiet:
        print("built %s  sha256=%s  files=%d  epoch=%d (%s)" % (out, prov["artifact"]["sha256"], len(files),
                                                              epoch, epoch_src))
    return out, prov


def _ci_name():
    for var, name in (("GITHUB_ACTIONS", "github-actions"), ("TF_BUILD", "azure-devops"),
                      ("GITLAB_CI", "gitlab"), ("JENKINS_URL", "jenkins")):
        if os.environ.get(var):
            return name
    return "local"


def verify(dist, src=None, allowed_signers=None, identity=None):
    """-> list of problem strings (empty = verified)."""
    problems = []
    sums_path = os.path.join(dist, SUMS)
    if not os.path.isfile(sums_path):
        raise ValueError("no %s in %s" % (SUMS, dist))
    with open(sums_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            m = re.match(r"^([0-9a-f]{64})\s+\*?(.+)$", line)
            if not m:
                problems.append("malformed line in SHA256SUMS: %r" % line[:80])
                continue
            p = os.path.join(dist, m.group(2))
            if not os.path.isfile(p):
                problems.append("MISSING  %s" % m.group(2))
            elif sha256_file(p) != m.group(1):
                problems.append("MISMATCH %s" % m.group(2))
            else:
                print("OK       %s" % m.group(2))
    if src:
        with open(os.path.join(dist, PROV), encoding="utf-8") as fh:
            prov = json.load(fh)
        recorded = prov.get("inputs", {})
        for rel, h in sorted(recorded.items()):
            p = os.path.join(src, rel)
            if not os.path.isfile(p):
                problems.append("SOURCE MISSING  %s" % rel)
            elif sha256_file(p) != h:
                problems.append("SOURCE CHANGED  %s" % rel)
        current = set(list_inputs(src, prov.get("excludes", []), skip_abs=[dist]))
        for rel in sorted(current - set(recorded)):
            problems.append("SOURCE NEW      %s (not in provenance)" % rel)
    if allowed_signers:
        ok = verify_sig(sums_path, allowed_signers, identity or "")
        if ok is False:
            problems.append("BAD SIGNATURE on SHA256SUMS")
        elif ok:
            print("OK       signature (%s)" % identity)
    return problems


def rebuild_check(src, fmt="tar.gz", excludes=()):
    tmp = tempfile.mkdtemp(prefix="attest-rebuild-")
    try:
        a = os.path.join(tmp, "a", "artifact." + fmt)
        b = os.path.join(tmp, "b", "artifact." + fmt)
        build(src, a, excludes, argv=[], quiet=True)
        build(src, b, excludes, argv=[], quiet=True)
        ha, hb = sha256_file(a), sha256_file(b)
        return ha == hb, ha, hb
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(description="Reproducible archive + SHA256SUMS + SBOM + provenance.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--src", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--exclude", action="append", default=[])
    b.add_argument("--sign-key")
    v = sub.add_parser("verify")
    v.add_argument("--dir", required=True)
    v.add_argument("--src")
    v.add_argument("--allowed-signers")
    v.add_argument("--identity")
    r = sub.add_parser("rebuild-check")
    r.add_argument("--src", required=True)
    r.add_argument("--format", choices=("tar.gz", "zip"), default="tar.gz")
    r.add_argument("--exclude", action="append", default=[])
    s = sub.add_parser("sign")
    s.add_argument("--file", required=True)
    s.add_argument("--key", required=True)
    vs = sub.add_parser("verify-sig")
    vs.add_argument("--file", required=True)
    vs.add_argument("--allowed-signers", required=True)
    vs.add_argument("--identity", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            build(a.src, a.out, a.exclude, argv=argv, sign_key=a.sign_key)
            return 0
        if a.cmd == "verify":
            problems = verify(a.dir, a.src, a.allowed_signers, a.identity)
            for p in problems:
                print(p)
            return 1 if problems else 0
        if a.cmd == "rebuild-check":
            same, ha, hb = rebuild_check(a.src, a.format, a.exclude)
            print("%s  build1=%s  build2=%s" % ("REPRODUCIBLE" if same else "NOT REPRODUCIBLE", ha, hb))
            return 0 if same else 1
        if a.cmd == "sign":
            sig = sign_file(a.file, a.key)
            if sig:
                print("signed %s" % sig)
            return 0
        if a.cmd == "verify-sig":
            ok = verify_sig(a.file, a.allowed_signers, a.identity)
            print({True: "OK signature", False: "BAD signature", None: "SKIPPED"}[ok])
            return 1 if ok is False else 0
    except (ValueError, OSError, RuntimeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
