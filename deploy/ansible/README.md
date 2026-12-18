# HomeHub Ansible deployment

`deploy/ansible/` contains a builtin-only Ansible role that installs HomeHub natively
on Debian 11, 12, or 13. It sets up a service account, Python virtualenv, gunicorn,
systemd, and Nginx without Docker. It is idempotent and supports 64-bit Raspberry Pi
(`aarch64`) and x86_64 hosts.

## Requirements

- A 64-bit target: `uname -m` must print `aarch64` or `x86_64`.
- Debian 11, 12, or 13. Debian 11 gets the EOL apt repository fix automatically.
- SSH access and an account that can run `sudo`. Add `-K` if sudo prompts for a password.
- Outbound HTTPS to GitHub (or whichever repository you configure), `astral.sh`, and the
  Tailwind release page.
- Port 80 free if `homehub_manage_nginx` is true (the default).
- The target must be reachable from the controller, and `homehub_repo` must be reachable
  from the target itself.

The role was tested with `ansible-core` 2.18.1. It uses builtin modules only, so no Galaxy
collections are required.

## Files

```text
deploy/ansible/
├── ansible.cfg
├── inventory.example.yml
├── group_vars/all.yml
├── site.yml
├── uninstall.yml
└── roles/
    ├── homehub/
    │   ├── defaults/main.yml
    │   ├── handlers/main.yml
    │   ├── tasks/
    │   │   ├── main.yml
    │   │   ├── preflight.yml
    │   │   ├── user.yml
    │   │   ├── apt.yml
    │   │   ├── swap.yml
    │   │   ├── app.yml
    │   │   ├── media_cifs.yml
    │   │   ├── build.yml
    │   │   ├── service.yml
    │   │   ├── nginx.yml
    │   │   └── verify.yml
    │   └── templates/
    │       ├── homehub.service.j2
    │       └── homehub.nginx.j2
    └── homehub_uninstall/
        ├── defaults/main.yml
        ├── handlers/main.yml
        └── tasks/main.yml
```

## Quick start

From `deploy/ansible/`:

```bash
cp inventory.example.yml inventory.yml
$EDITOR inventory.yml

# First deploy on a new host: run without --check
ansible-playbook -i inventory.yml site.yml

# Later previews
ansible-playbook -i inventory.yml site.yml --check --diff
```

On a brand-new host, do not rely on `--check`: the skipped `git` clone would create files
that later tasks read. After the first apply, `--check --diff` is a safe preview.

Use tags to run one part:

```bash
ansible-playbook -i inventory.yml site.yml --tags packages    # apt sources + system packages
ansible-playbook -i inventory.yml site.yml --tags swap        # aarch64 swap file
ansible-playbook -i inventory.yml site.yml --tags app         # checkout, venv, dependencies, config
ansible-playbook -i inventory.yml site.yml --tags media_cifs  # optional CIFS mount for media/
ansible-playbook -i inventory.yml site.yml --tags build       # Tailwind + translations
ansible-playbook -i inventory.yml site.yml --tags service     # systemd unit
ansible-playbook -i inventory.yml site.yml --tags nginx       # Nginx site
ansible-playbook -i inventory.yml site.yml --tags verify      # /healthz checks
```

`preflight.yml` and `user.yml` are tagged `always`, so validation runs even with a tag.

## Inventory example

```yaml
all:
  children:
    homehub:
      hosts:
        pi:
          ansible_host: 192.168.1.50
          ansible_user: pi
          # Never let discovery pick a broken /usr/local Python:
          # ansible_python_interpreter: /usr/bin/python3

        # test-server:
        #   ansible_host: 192.168.31.55
        #   ansible_user: dtsirul
        #   homehub_user: homehub
        #   homehub_create_user: true
        #   homehub_language: ru

      vars:
        homehub_version: PI-branch
        homehub_server_name: "_"
        # homehub_language: ru
        # homehub_timezone: Europe/Berlin
        # homehub_client_max_body_size: 1024m
        # homehub_repo: "https://github.com/Storager/homehub.git"
        # homehub_media_cifs_enabled: true
        # homehub_media_cifs_share: "//nas.local/Media/HomeHub"
```

Copy it and edit the hosts. Do not commit `inventory.yml`; it is gitignored.

## Repository and version

`homehub_repo` and `homehub_version` control what the target checks out. They can be set
in `inventory.yml` under `homehub: vars`, under an individual host, or on the command line
with `-e`. Precedence follows normal Ansible variable precedence: host variables override
group variables, which override role defaults.

Defaults in `roles/homehub/defaults/main.yml`:

```yaml
homehub_repo: "https://github.com/Storager/homehub.git"
homehub_version: "PI-branch"
```

The `ansible.builtin.git` task runs on the **target**, not on the controller. Set
`homehub_repo` to a URL or path the target can reach, for example a GitHub URL or a local
bare repository already copied to the target. If you use an `ftp://` repository, the
target needs a working `git-remote-ftp` helper. `homehub_version` can be a branch, tag, or
commit; pinning a release tag makes deploys reproducible.

## Variables

### Account and paths

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_user` | `ansible_user` | account that owns the checkout and runs the service |
| `homehub_group` | `homehub_user` | group that owns the checkout |
| `homehub_create_user` | `false` | create `homehub_user` if it is missing |
| `homehub_user_home` | real home from passwd | overrides the service account's home directory |
| `homehub_home` | `{{ homehub_user_home }}/homehub` | application directory |
| `homehub_python_version` | `3.12` | Python version installed by `uv` |
| `homehub_bind` / `homehub_port` | `127.0.0.1` / `5000` | gunicorn binding |
| `homehub_run_healthcheck` | `true` | verify `/healthz` on gunicorn and through Nginx |
| `homehub_timezone` | empty | set the system timezone when non-empty |

Derived paths such as `homehub_uv`, `homehub_tailwind_bin`, `homehub_state_dir`,
`homehub_proxy_host`, and `homehub_health_host` are normally left at their defaults.

### Source

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_repo` | `https://github.com/Storager/homehub.git` | git repository fetched on the target |
| `homehub_version` | `PI-branch` | branch, tag, or commit to deploy |

### Swap

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_ensure_swap` | `true` | on `aarch64`, add a 1 GB swap file when no swap is active |
| `homehub_swapfile` | `/swapfile` | swap file managed by the role |
| `homehub_swap_size_mb` | `1024` | swap file size in MiB |

`x86_64` targets are left alone. On `aarch64`, if any swap is already active (for example
a distribution `/var/swap`), the role leaves it alone. Setting `homehub_ensure_swap: false`
skips all swap tasks.

### Optional CIFS media mount

By default `media/` stays on the local filesystem in `~/homehub/media`. To download media
directly to a CIFS share, opt in:

```yaml
homehub_media_cifs_enabled: true
homehub_media_cifs_share: "//192.168.1.10/Media/HomeHub"
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_media_cifs_enabled` | `false` | mount `media/` from CIFS instead of the local filesystem |
| `homehub_media_cifs_share` | empty | UNC share for the optional CIFS mount |
| `homehub_media_cifs_mountpoint` | `{{ homehub_home }}/media` | local mountpoint |
| `homehub_media_cifs_options` | guest/SMB 3.0 options | mount options written to `/etc/fstab` |

The default options are:

```yaml
homehub_media_cifs_options: >-
  guest,vers=3.0,soft,forceuid,forcegid,uid={{ homehub_user }},gid={{ homehub_group }},file_mode=0664,dir_mode=0775,actimeo=30,iocharset=utf8,_netdev,nofail,x-systemd.device-timeout=15
```

`homehub_media_cifs_options` is replaced, not merged, when you override it. Keep
`nofail`, `_netdev`, `x-systemd.device-timeout`, and matching `uid`/`gid`. For a NAS that
only accepts SMB1, use the same options with `vers=1.0`; for example with a service user
named `pi`:

```yaml
homehub_media_cifs_options: "guest,vers=1.0,soft,forceuid,forcegid,uid=pi,gid=pi,file_mode=0664,dir_mode=0775,actimeo=30,iocharset=utf8,_netdev,nofail,x-systemd.device-timeout=15"
```

The role installs `cifs-utils`, mounts the share at `~/homehub/media`, records it in
`/etc/fstab`, and makes `homehub.service` depend on the mount with `RequiresMountsFor` and
`ExecStartPre=/usr/bin/mountpoint -q`. `nofail` prevents a failed NAS mount from blocking
boot, but HomeHub itself will not start until the mountpoint is actually mounted, so it
cannot silently write media to the local folder.

Enabling the mount hides any existing files in the local `~/homehub/media` directory, so
back them up first. Keep `data/` on the local filesystem: SQLite in WAL mode cannot safely
run from CIFS. Turning the flag off does not remove an existing mount or fstab entry; unmount
it and remove the entry manually, or run the uninstall playbook with
`-e homehub_uninstall_remove_media_cifs=true`.

The application setting `media_fragment_dir` in `config.yml` is separate from this role
option. It defaults to `/dev/shm/homehub-media`; set it to empty to disable the RAM-backed
fragment directory. On a 1 GB Raspberry Pi `/dev/shm` is typically about 500 MiB, though
only active download fragments occupy it.

### Packages and build

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_fix_debian11_apt` | `true` on Debian 11 | rewrite apt sources to Yandex + archive |
| `homehub_install_build_tools` | `false` | install compilers and headers for source builds |
| `homehub_packages` | base package list | packages installed with apt |
| `homehub_build_packages` | build headers | extra packages when `homehub_install_build_tools` is true |
| `homehub_tailwind_version` | `v3.4.19` | standalone Tailwind version |

The default package list is `acl`, `ca-certificates`, `curl`, `git`, `tzdata`, `ffmpeg`,
`ghostscript`, and `nginx`. `acl` provides `setfacl` for Ansible when `become_user` differs
from the SSH account.

### `config.yml` and Nginx

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_config_src` | empty | local file used to seed `config.yml` |
| `homehub_config_force` | `false` | overwrite an existing `config.yml` (back it up first) |
| `homehub_language` | `ru` | UI language written into `config.yml` when non-empty |
| `homehub_manage_nginx` | `true` | write the site, remove the default site, reload Nginx |
| `homehub_base_path` | empty | optional URL prefix such as `/homehub`; written to `config.yml` and the Nginx site |
| `homehub_server_name` | `_` | Nginx `server_name` |
| `homehub_nginx_port` | `80` | Nginx listen port |
| `homehub_client_max_body_size` | `1024m` | Nginx upload limit; keep it at least `max_upload_mb` |
| `homehub_remove_default_site` | `true` | remove `/etc/nginx/sites-enabled/default` |

Set `homehub_base_path: /homehub` to publish HomeHub at `http://<host>/homehub/` instead of the
root. The generated Nginx site redirects `/homehub` to `/homehub/` and proxies `/homehub/` to
gunicorn while stripping the prefix; the role also writes `base_path: "/homehub"` into
`config.yml` so pages, assets, redirects, the API and PWA links carry the prefix. Leave it
empty for the default root deployment; an existing `base_path` in `config.yml` is left alone
when the variable is empty. The direct gunicorn `/healthz` stays at the root, and the Nginx
health check uses `/homehub/healthz`.

## What the playbook does

1. Verifies the target is Debian 11 or newer and 64-bit (`aarch64` or `x86_64`).
2. On Debian 11, rewrites `/etc/apt/sources.list` so every active Debian repository appears
   first on `mirror.yandex.ru` and then as an `archive.debian.org` duplicate. Comments and
   third-party repositories such as `archive.raspberrypi.org` are preserved. It also writes
   `/etc/apt/apt.conf.d/99homehub-archive` with `Acquire::Check-Valid-Until "false";` and
   refreshes the apt cache.
3. Installs `acl`, `ca-certificates`, `curl`, `git`, `tzdata`, `ffmpeg`, `ghostscript`, and
   `nginx`.
4. On `aarch64`, adds a 1 GB `/swapfile` when no swap is active and records it in
   `/etc/fstab`. `x86_64` targets and hosts with active swap are left alone.
5. Installs `uv` for the service user, installs Python, creates `.venv`, and runs
   `uv pip install -r requirements.txt`. It deliberately uses `install -r`, not `pip sync`,
   because `requirements.txt` lists direct packages only.
6. Downloads the architecture-specific Tailwind binary, rebuilds `static/output.css` only
   when inputs change, syncs local translation catalogs, and compiles `.mo` files when
   needed.
7. Checks out `homehub_version`, keeps an existing `config.yml` (copying `config-example.yml`
   when missing), and sets `language` and `base_path` when `homehub_language` and
   `homehub_base_path` are configured.
8. Creates and owns `data/`, `uploads/`, `media/`, and `pdfs/` (skipping `media/` when the
   optional CIFS mount is enabled).
9. Writes the systemd unit with `Environment=HOME` and `Environment=PATH`, then enables and
   starts the service. With CIFS enabled, it also adds mount dependencies and a mountpoint
   precondition.
10. Writes the Nginx site, removes the default site when configured, validates the
    configuration, and reloads Nginx.
11. Waits for `/healthz` on gunicorn and through Nginx.

## Idempotency and preserved data

- Packages and services use declarative modules; the git checkout is fixed at
  `homehub_version`.
- Checksum markers in `~/.local/state/homehub/` prevent unnecessary dependency installs,
  stylesheet rebuilds, translation recompiles, and Tailwind downloads.
- Template changes notify systemd and Nginx only when a file actually changes.
- The checkout is reset on every run, so translation catalogs copied during the build never
  block a later update.
- `config.yml`, `data/`, `uploads/`, `media/`, and `pdfs/` are gitignored and preserved.
- A second run on an unchanged host reports `changed=0`.

## Updating HomeHub

1. Set `homehub_version` in `inventory.yml` to the tag, branch, or commit you want, or leave
   it on `PI-branch` to follow the branch.
2. Run the playbook again. It updates the checkout, reinstalls dependencies only when
   `requirements.txt` changes, rebuilds CSS/translations only when needed, and restarts the
   service once.
3. Keep the existing `config.yml`, or set `homehub_config_force: true` to replace it.

## Manual steps that remain

- The admin password is interactive only:
  ```bash
  sudo -u <user> ~/homehub/.venv/bin/flask set-admin-password
  ```
- HTTPS is out of scope; the generated Nginx site is HTTP only.
- The playbook does not create backups. Use the backup instructions before upgrades.

## Uninstall

`uninstall.yml` stops and disables HomeHub, removes its systemd unit and Nginx site, and
leaves `config.yml`, `data/`, `uploads/`, `media/`, `pdfs/`, the service user, and installed
packages untouched. Preview it first:

```bash
cd deploy/ansible
ansible-playbook -i inventory.yml uninstall.yml --check --diff
ansible-playbook -i inventory.yml uninstall.yml
```

To delete more, set the relevant flags in `inventory.yml` or with `-e`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `homehub_uninstall_stop_service` | `true` | stop and disable HomeHub |
| `homehub_uninstall_remove_service` | `true` | remove the systemd unit |
| `homehub_uninstall_remove_nginx` | `true` | remove the Nginx site |
| `homehub_uninstall_remove_app` | `false` | remove the checkout |
| `homehub_uninstall_remove_state` | `false` | remove the state directory |
| `homehub_uninstall_remove_user` | `false` | remove the service user |
| `homehub_uninstall_remove_user_home` | `false` | also remove the service user's home |
| `homehub_uninstall_remove_group` | `false` | remove the service group |
| `homehub_uninstall_remove_packages` | `false` | remove `homehub_uninstall_packages` |
| `homehub_uninstall_packages` | `[]` | package list removed when enabled |
| `homehub_uninstall_remove_swap` | `false` | disable and remove the managed swap file |
| `homehub_uninstall_remove_media_cifs` | `false` | unmount media CIFS and remove its fstab entry |

Take a backup before enabling any destructive flag. `homehub_uninstall_remove_app` will
remove the checkout, and `homehub_uninstall_remove_media_cifs` unmounts the CIFS share
before removing files.

## Troubleshooting

### Python interpreter discovery

On some hosts a manually built `/usr/local/bin/python3.11` lacks the standard library and
Ansible fails during fact gathering with `No module named 'encodings'`. Pin a working
system interpreter per host:

```yaml
pi:
  ansible_python_interpreter: /usr/bin/python3
```

Verify on the target:

```bash
/usr/bin/python3 --version
/usr/bin/python3 -c "import encodings; print('ok')"
```

### `setfacl` / `chmod A+user:...` errors

When `homehub_user` differs from the SSH account, Ansible needs POSIX ACL tools on the
target. The role installs `acl`; if an earlier run failed before that package was present,
install it manually once:

```bash
sudo apt-get update && sudo apt-get install -y acl
```

### CIFS mount failures

Check the actual mount and systemd unit:

```bash
findmnt -T ~/homehub/media -o SOURCE,FSTYPE,OPTIONS
sudo systemctl cat homehub | grep -E 'RequiresMountsFor|ExecStartPre'
sudo dmesg | grep -i cifs | tail
```

If the NAS only accepts SMB1, override `homehub_media_cifs_options` with `vers=1.0` and
keep the rest of the options. `nofail` lets the host boot without the NAS, but HomeHub
remains stopped until the mountpoint is mounted; mount it and restart `homehub`.
