# Env Doctor remediations

Each section matches a finding id prefix. Do the fixes in order: trust problems hide behind proxy
problems, and proxy problems hide behind PATH problems.

## tool

- **Not on PATH:** install it from the approved software catalogue, then open a **new** shell, since
  PATH is read at shell start. Check with `where <tool>` (Windows) or `command -v <tool>`.
- **Found but did not run:** a shim may be broken, an application-control policy may block the binary,
  or two installs may conflict. Run `where <tool>` and remove the stale entry from PATH.
- **Too old:** install the required version alongside the old one. Use `py -3.x` on Windows, `nvm`/`fnm`
  for Node, or a `global.json` for dotnet. Pin it in the project so the next person gets the same version.
- **Containers not allowed:** build images in CI instead, or use rootless Podman if that is allowed.

## proxy

- Set both cases: `HTTPS_PROXY` / `HTTP_PROXY` (and lowercase, for tools that only read those).
- `NO_PROXY=localhost,127.0.0.1,.<internal-domain>`. Without it, internal hosts get routed to the
  proxy and fail authentication.
- **Never put credentials in the proxy URL.** They end up in shell history, logs and child processes.
  Use an authenticating local relay or OS-integrated proxy auth.
- Per tool: `npm config set proxy/https-proxy`, `pip config set global.proxy`, and
  `git config --global http.proxy`. Prefer the env vars, which every tool reads.

## corporate-ca

TLS inspection re-signs traffic with a corporate root CA. The OS trusts it, but Python, Node, pip and
git each ship their own trust store and do not.

1. Export the roots to PEM. Use `powershell -NoProfile -File powershell/env-doctor.ps1 -ExportCaBundle
   %USERPROFILE%\certs\ca-bundle.pem` on Windows (add `-Subject '<issuer-fragment>'` to export only the
   inspection CA). On Linux, use the distro bundle (`/etc/ssl/certs/ca-certificates.crt`); on macOS, use
   `security find-certificate -a -p /Library/Keychains/System.keychain`.
2. Point every runtime at it:
   - `REQUESTS_CA_BUNDLE` and `SSL_CERT_FILE`: Python `requests`, `ssl` and `httpx`
   - `PIP_CERT`, or `pip config set global.cert <pem>`
   - `NODE_EXTRA_CA_CERTS`: Node **adds** these to its built-in roots
   - `git config --global http.sslCAInfo <pem>`, or on Windows `git config --global
     http.sslBackend schannel` to use the OS store
3. Re-run with `--online` so `ca:verify` proves it.

Do **not** disable verification (`verify=False`, `NODE_TLS_REJECT_UNAUTHORIZED=0`,
`git -c http.sslVerify=false`). That is the finding an auditor will write up.

## package-index

- pip: `pip config set global.index-url https://<package-mirror>.example.com/simple/`
- npm: an `.npmrc` with `registry=https://<package-mirror>.example.com/npm/`. Keep the auth token
  in the user-level `.npmrc` or an env var, never in the repo.
- If the mirror answers 401/403, request access to the feed; it is not a network fault.

## windows

- Long paths (admin): `Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem
  LongPathsEnabled 1`, then `git config --global core.longpaths true`. If you have no admin rights,
  clone to a short root such as `C:\src\`.

## write

- Synced folders (cloud-drive "Documents") lock files and break `node_modules` and virtualenvs. Work in
  a local folder such as `C:\src\` or `~/src/`.

## git

- `core.autocrlf`: `input` on every machine, plus a committed `.gitattributes` (`* text=auto eol=lf`,
  `*.ps1 text eol=crlf`, `*.bat text eol=crlf`). The attributes file wins over each person's setting,
  which is the point.

## disk

- `pip cache purge`, `npm cache clean --force`, `docker system prune`, and remove old virtualenvs and
  `node_modules`.

## clock

- Windows: `w32tm /resync`. Linux: `chronyc makestep` or `timedatectl set-ntp true`. Skew over a few
  minutes breaks TLS validity checks, SSO tokens, signed URLs and TOTP.

## preflight

- A failed preflight check names its type and target. Fix the target, or correct the check in the
  gates file. An empty `preflight.checks` fails closed on purpose: verifying nothing is not a pass.
