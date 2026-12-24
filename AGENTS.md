# Agent guide

This repo is a QMK/VIA port for one keyboard, the 61-key Redragon K630W-RGB with an Evision VS11K28A controller, plus macOS tools to back it up and flash it. The repo is public. A wrong instruction can break a stranger's keyboard.

Before you build, test or change code, read [docs/development.md](docs/development.md). It has the build, the tests, the code map and the files that must change together. Before you commit, read [CONTRIBUTING.md](CONTRIBUTING.md).

## Safety rules

- **Do not access USB unless the user clearly asks for it in this task.** The keyboard may be in use, and it may be the only one. A request to build, test or edit docs is not a request to access USB.
- **Never add `--send` on your own.** `flash_macos.py install --send` erases the boot marker. The keyboard cannot type again until a flash succeeds. Ask right before you run it, and check that the user has a second keyboard.
- Do not tell the user to hold Esc while connecting the keyboard, or to press a VIA **Reset** key, except as a step of a planned flash. Both erase the boot marker.
- Do not flash after a failed build or test. `build/` can still hold a bundle that passes the hash checks. `flash_macos.py install` refuses after a failed run of `build_firmware.py`, but it does not know about tests you run yourself, and `restore` only prints a warning. Never edit `tests_passed` in `build/manifest.json` to get around this.
- Never weaken or bypass a check: bootloader fingerprint, ROM matrix, hashes, flash limits, Esc row 1, USB location. A failed check means stop.
- Never make a safety warning in the docs weaker, and never remove one.
- Do not claim that something works on hardware unless the user tested it. [docs/validation.md](docs/validation.md) holds the hardware record.

## What touches USB

Without a clear request from the user, run only the commands marked **None**. Listing devices also counts as USB access.

| Command                                                            | USB access                                                |
| ------------------------------------------------------------------ | --------------------------------------------------------- |
| `tools/build_firmware.py`, also with `--package-only`              | **None**. A full build needs Docker and the network       |
| Tests in [docs/development.md](docs/development.md#tests)          | **None**                                                  |
| `build/evision_backup_macos --self-test`                           | **None**                                                  |
| `tools/prepare_backup.py`                                          | **None**, but it writes the recovery record in `backups/` |
| `build/list_usb_macos`, `build/evision_backup_macos` without flags | Lists devices, opens none                                 |
| `tools/flash_macos.py`: `status`, or a dry run without `--send`    | Can open the keyboard; sends no flash or boot command     |
| `build/via_probe_macos`, `build/evision_backup_macos --send ...`   | Opens the keyboard and sends read requests                |
| `tools/flash_macos.py install --send` or `restore --send`          | **Erases and writes flash**                               |

Do not run `build/evision_flash.py` directly. It skips the backup, recovery-row and USB location checks in `flash_macos.py`.

## Backups and private files

- `backups/` holds the stock firmware backup and `recovery.json`, which has absolute paths. It is the only way back to stock. Git ignores it, so a new clone or worktree does not have it. If it is missing, ask the user where it is.
- **Never run `git clean` with `-x` or `-X`, and never remove a worktree or clone before you check it for `backups/`.** Ignored files are deleted without a way back.
- A stock backup can only be read while the stock firmware runs. After QMK is flashed, a lost backup cannot be made again.
- Never commit or print backups, macro dumps, serial numbers, USB locations or personal paths. See [docs/privacy.md](docs/privacy.md).

## Checks

- Code: see [Tests](docs/development.md#tests). The full suite fails without a finished build in `build/`; this is not a bug. Use the checks without a build there instead.
- Docs: `prettier --check '**/*.md'` if Prettier is installed (this repo does not provide it), then check every link and anchor you changed.
