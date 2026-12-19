# Podman

Run the same images and compose file without a root daemon.

**Technology:** Podman 4+ (rootless), plus `podman compose` or podman-compose

## Why

Answers *"what if Docker Desktop is not approved here?"*. Many locked-down workstations and build hosts
forbid a root-owned daemon or a commercially licensed desktop tool. Podman needs neither: it is
daemonless and rootless by default. It reads the same Dockerfile (or Containerfile) and runs the compose
file in `../compose/`.

## Usage

```bash
# build with the same flags and labels
podman build $(python ../labels.py --format build-args) -t app:1.0.0 -f ../docker/python/Dockerfile .

# lint first; the linter works with any engine
python ../container_lint.py ../docker/python/Dockerfile --allowed-registry registry.example.com

# start the local dependencies
podman compose --env-file ../compose/.env -f ../compose/compose.yaml up -d

# run the restricted manifests the Kubernetes way, locally
podman kube play ../k8s/deployment.yaml
```

### Inputs

| Setting | Where | Meaning |
|---|---|---|
| registry mirror | `~/.config/containers/registries.conf` | sends `docker.io` and other registries to the internal mirror (example below) |
| short names | same file | `short-name-mode = "enforcing"`, so `FROM python` cannot resolve to an unexpected registry |
| signature policy | `~/.config/containers/policy.json` | optionally `reject` every registry except yours |

```toml
# ~/.config/containers/registries.conf
unqualified-search-registries = ["registry.example.com"]
short-name-mode = "enforcing"

[[registry]]
prefix = "docker.io"
location = "registry.example.com/dockerhub"
```

## Output

You get the same images and containers as with Docker. `podman generate kube <container>` turns a
running container into a manifest you can diff against `../k8s/`.

## Notes

- **Not executed here.** Podman is not installed in the authoring environment. This page describes
  standard Podman behaviour.
- Rootless containers cannot bind ports below 1024, which is why the templates listen on 8080.
- Podman and Buildah store `HEALTHCHECK` only when the image is built with `--format docker`. With the
  default OCI format the instruction is dropped. In that case, build with `--format docker`, pass
  `--health-cmd` to `podman run`, or rely on the orchestrator's probes.
- `RUN --mount=type=secret` (used in the Java template) works in Buildah:
  `podman build --secret id=maven_settings,src=settings.xml ...`.
