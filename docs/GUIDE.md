# uas-sec-p4-cc: guide

This repo is the companion-computer work package (P4) of a drone (UAS) security program. It holds a small Python proxy that sits on the drone's companion computer, between the ground control station link and the flight controller, and decides which MAVLink messages and commands from the ground may reach the flight controller, how often, and with what record kept. Its tests run the proxy against a simulated PX4 autopilot and are the program's evidence for verification item VE-10, which is only partly evidenced so far. The proxy itself is meant to run later on a hardened companion-computer image.

## How it fits

Terms used in this guide: **GCS** is the ground control station, **FC** the flight controller, **CC** the companion computer, **MAVLink** the drone messaging protocol, and **SITL** (software in the loop) PX4 running as an ordinary process instead of on flight hardware.

- **Requirements come from P1** (`Yoon-SSE/uas-sec-p1-architecture`): SR-011 (message allowlist with six always-dropped types), SR-012 (per-message rate limits) and SR-013 (command log), verified as VE-10 per P1's `docs/08-verification-plan.md` (`README.md`, section "Purpose").
- **Program items carried here:** VE-09 to VE-11 belong to P4; only VE-10 has been started (`README.md`, section "Scope"). The threats it gives evidence for (THR-003, -004, -005, -029, -050, -051, -057) are traced in `docs/evidence/VE-10.md`.
- **Pins copied from P3** (`samyoon727ca/uas-sec-p3-pki` at commit `eaa2824`): PX4 `v1.18.0-rc2` at commit `6d1773f4…`, the `px4-dev` build container by digest, and pymavlink `2.4.50` (`.github/workflows/sitl.yml:7-15`, `:30-35`, `:43`). The workflow says to change them only when P3 moves its pin.
- **Python dependencies:** `pymavlink` and `pyyaml`, both unpinned in `pyproject.toml:11-14`; Python 3.10 or newer (`pyproject.toml:10`). Dev tools are `pytest` and `ruff`.
- **Comparison baseline:** mavlink-router's per-endpoint message-ID filters; the proxy adds command-ID filtering, per-peer rates and a per-peer command log (`README.md`, section "Baseline").
- **What depends on it:** nothing in this repo shows another repo consuming it. Its output is the VE-10 evidence page.

## How it works

The installed command `cc-proxy` (`pyproject.toml:16-17`) runs `main` in `src/cc_proxy/proxy.py:403`. It loads the policy, opens the command log, starts the proxy thread and prints counters when stopped.

```text
GCS datagram ──> peer lookup ──> split into frames ──> classify ──> rate limit ──> send to FC
 (UDP, uplink)   policy.py        proxy.py             classifier.py  ratelimit.py   proxy.py
                                                                                   │
                                     every COMMAND_LONG / COMMAND_INT ──> cmdlog.py (JSON lines)

FC datagram (downlink) ──> relayed unchanged to the last 8 GCS addresses that had a frame forwarded
```

1. **Policy load** (`src/cc_proxy/policy.py`). `policy.yaml` is read and every message and command name is resolved against pymavlink's `common` dialect; an unknown name or key is a load error (`src/cc_proxy/policy.py:116-145`, `:159-167`). `cc-proxy` exits 2 on a bad policy (`src/cc_proxy/proxy.py:423-427`).
2. **Peer lookup.** The packet's source IP is matched against each peer's `allowed_ips`, longest prefix wins (`src/cc_proxy/policy.py:85-99`). A **peer** is a named sender, for example `gcs-primary`; the map is meant to copy WireGuard AllowedIPs. A source no peer covers has all its frames dropped as `unknown_peer` (`src/cc_proxy/proxy.py:301-305`).
3. **Frame split.** One datagram can carry several frames; `split_frames` cuts it into views of the received bytes without copying (`src/cc_proxy/proxy.py:142-158`).
4. **Classify** (`src/cc_proxy/classifier.py:82-132`). Checks in order: frame structure and exact length, known message ID and checksum, the six SR-011 exclusions (which win over the allowlist), the message allowlist, and for `COMMAND_LONG` / `COMMAND_INT` the `MAV_CMD` allowlist. Header fields are read from the bytes; nothing is decoded and re-encoded.
5. **Rate limit** (`src/cc_proxy/ratelimit.py`). Only allowed frames reach this step. Each `(peer, message type)` has a token bucket that starts full at `burst` and refills at `rate` per second; an empty bucket means a `rate_limited` drop (`src/cc_proxy/ratelimit.py:38-48`, `:63-69`).
6. **Send to FC.** The frame slice is sent as one datagram on a socket connected to the FC address. If the send fails because of an ICMP error left by an earlier send, it is retried once; a send that still fails is counted as a `send error` drop (`src/cc_proxy/proxy.py:316-321`, `:337-348`).
7. **Command log** (`src/cc_proxy/cmdlog.py`). Every command frame that passed the structure, checksum and message-allowlist checks is written as one JSON line, forwarded or dropped, and flushed at once (`src/cc_proxy/cmdlog.py:163-185`, `:205-207`). Drop lines are capped at 10 per peer per second, with a `drop_suppressed` summary line (`src/cc_proxy/cmdlog.py:72`, `:168-203`). The format is described in `README.md`, section "Command log (SR-013)".
8. **Downlink.** Datagrams from the FC address are sent unchanged to up to 8 recent GCS addresses (`src/cc_proxy/proxy.py:76`, `:330-335`, `:350-373`). Downlink is not filtered.
9. **Counters.** Every uplink frame lands in exactly one counter, forwarded or dropped by reason, plus per-peer totals; `Proxy.stats()` returns them and `main` prints them on exit (`src/cc_proxy/proxy.py:252-263`, `:462`).

## Code map

| Path | What's there |
|---|---|
| `src/cc_proxy/proxy.py` | UDP proxy: sockets, uplink pipeline, downlink relay, counters, the `cc-proxy` command line |
| `src/cc_proxy/classifier.py` | Pure function `classify(frame, policy)`: frame parsing, checksum, SR-011 allowlist and exclusions, `MAV_CMD` check |
| `src/cc_proxy/policy.py` | Loads and validates `policy.yaml`, resolves names to IDs, maps source IP to peer |
| `src/cc_proxy/ratelimit.py` | SR-012 token buckets keyed by `(peer, message ID)` |
| `src/cc_proxy/cmdlog.py` | SR-013 JSON-lines command log, drop-line cap, file mode `0600` |
| `policy.yaml` | Exclusions, allowlists, rates, peer map; `status: proposed` |
| `tests/test_*.py` | Unit tests, no PX4 needed |
| `tests/sitl/` | PX4 SITL tests; `conftest.py` sets up the direct and proxied connections |
| `docs/evidence/VE-10.md` | Which test gives evidence for which requirement and threat, and what is still missing |
| `.github/workflows/ci.yml` | Lint and unit tests |
| `.github/workflows/sitl.yml` | Builds PX4 SITL at the pinned commit, runs the SITL tests |

## Run it and test it

Set up and check, as the README (section "Development") and `.github/workflows/ci.yml` do. CI uses Python 3.10 on `ubuntu-latest`.

```sh
pip install -e .[dev]
ruff check .
pytest -m "not sitl"
```

Run the proxy (from `README.md`, section "Running the proxy"):

```sh
cc-proxy --policy policy.yaml --listen 0.0.0.0:14550 --fc 127.0.0.1:14580   [--command-log cc-commands.jsonl]
```

Add `-v` to log every drop (`src/cc_proxy/proxy.py:416`). Ctrl-C or SIGTERM stops it and prints the counters.

**SITL tests** need a running PX4 SITL; they are marked `sitl` (`pyproject.toml:28-32`).

```sh
pytest -m sitl
```

- Without a PX4 HEARTBEAT within 3 s they are skipped, so plain `pytest` works without PX4. With `CC_SITL_REQUIRED=1` the wait is 120 s and a missing PX4 fails the run (`tests/sitl/conftest.py:65-80`).
- The tests expect PX4's GCS link to send to UDP 14550 and its offboard link to listen on 14580 (`tests/sitl/conftest.py:58-60`).
- CI (`.github/workflows/sitl.yml`) runs on `ubuntu-24.04` inside the pinned `px4-dev` container. It clones PX4 and checks the commit, restores or builds `px4_sitl_default`, installs the package with pymavlink 2.4.50, starts PX4 headless with the SIH model (`PX4_SIM_MODEL=sihsim_quadx`), and runs `python3 -m pytest -m sitl -v -p no:cacheprovider` with `CC_SITL_REQUIRED=1` (`.github/workflows/sitl.yml:90-114`). The PX4 console log and build info are uploaded as the `sitl-results` artifact.
- The signing tests generate a fresh key in each run; no key is stored in the repo. An interrupted run can leave a key in PX4's working directory; the session then fails at the start and asks for a fresh SITL directory (`tests/sitl/conftest.py:145-151`).
- One unit test needs Linux's `/dev/full` and is skipped elsewhere; a platform-neutral variant runs everywhere (`tests/test_cmdlog.py:352-381`).

## What's verified

The full trace from requirement and threat to test, with the oracle type of each, is in `docs/evidence/VE-10.md`. In short:

**Unit tests (CI workflow, no PX4):**

- Policy loading rejects unknown names, keys, bad rates and bad peer maps, and the repo's `policy.yaml` loads as `proposed`: `tests/test_policy.py`.
- The classifier drops the six exclusions (also when they are allowlisted), messages not on the allowlist, unknown message IDs, disallowed commands, and malformed, truncated, trailing-byte and bad-checksum frames; it forwards allowed, signed and MAVLink 1 frames: `tests/test_classifier.py`. `test_command_offsets_match_pymavlink` checks the hard-coded command field offset against pymavlink.
- Token bucket maths, the `rate * t + burst` bound, and independent buckets per peer and per type: `tests/test_ratelimit.py`.
- The proxy over loopback sockets: byte-identical forwarding (also of signed frames), drops counted, multi-frame datagrams, downlink relay and its limits, unknown peers, rate-limited drops, the ICMP retry, and the command line starting and stopping: `tests/test_proxy_loopback.py`.
- Command log schema, UTC timestamps, peer names, drop-line cap and summary, fail-closed stop on a write error, exit code 1 on a close error, file mode `0600`: `tests/test_cmdlog.py`.

**SITL tests (sitl workflow, PX4 v1.18.0-rc2):**

- FTP blocked, shown differentially (PX4 answers directly, not through the proxy): `tests/sitl/test_differential_ftp.py`.
- `SERIAL_CONTROL`, `SETUP_SIGNING`, `ADSB_VEHICLE`, `RADIO_STATUS` blocked differentially, and `COLLISION` checked egress-only: `tests/sitl/test_excluded_types.py`.
- An allowed command is acked through the proxy: `tests/sitl/test_approved_command.py`.
- A flood is held to its rate and the forwarded requests are answered: `tests/sitl/test_flood.py`.
- Forwarded and dropped commands appear in the log: `tests/sitl/test_command_log.py`.
- Signed commands pass byte-for-byte and PX4 accepts them; unsigned or wrong-key commands are forwarded but PX4 rejects them: `tests/sitl/test_signed_passthrough.py`.

"Differential" means the same request is sent to PX4 directly and through the proxy, and only the direct one gets a reaction. "Egress-only" means only the proxy's own counters and sent frames are checked, because PX4 shows no reaction.

**Not tested or only documented:**

- The SITL results in `docs/evidence/VE-10.md` are marked "pending CI"; the page has not been updated with a CI run (`docs/evidence/VE-10.md:20`).
- `COLLISION`: no PX4 reaction can be observed, so nothing shows what PX4 would do with it.
- `RADIO_STATUS` throttling, the effect THR-051 names, is not exercised, because no SITL link uses software throttling.
- WireGuard, real hardware, the UART link and QGroundControl are not part of any test. All test traffic comes from loopback as the `cc-local` peer.
- The downlink fan-out risk described in the README is documented, not tested as an attack.
- The policy values themselves (allowlists, rates) are tested only as loaded, not as approved.

## Decisions and constraints

- **Byte-for-byte forwarding.** Frames are never decoded and re-encoded, so MAVLink 2 signatures survive (`src/cc_proxy/classifier.py:1-6`, `src/cc_proxy/proxy.py:11-12`). The proxy holds no signing key and does not verify signatures (`src/cc_proxy/classifier.py:20-21`); PX4 rejects unsigned and wrong-key commands once a key is set (`tests/sitl/test_signed_passthrough.py:20-25`).
- **Exact frame length.** A frame must be exactly its declared length, so a second frame cannot hide behind the first (`src/cc_proxy/classifier.py:10-13`, `:176-184`).
- **Exclusions win over the allowlist** (`src/cc_proxy/classifier.py:119-122`).
- **Proposed policy.** Only the six exclusions come from P1; the allowlists, rates and peer map are drafts awaiting owner approval (`policy.yaml:3-8`, `:13`). Reboot, storage and flight-termination commands are left off the command list on purpose (`policy.yaml:45-47`).
- **Peer identity is the source IP**, mirroring WireGuard AllowedIPs; this binding is assumed, not enforced, in this slice (`README.md`, section "Peers: source IP to peer (assumption)"). The same prefix under two peers is a load error (`src/cc_proxy/policy.py:227-230`).
- **Dropped commands are logged too**, so the log records attempts, not only what reached the FC (`src/cc_proxy/cmdlog.py:3-10`).
- **Drop lines are capped, forward lines are not.** The cap stops a command flood from filling the disk; forwarded commands are already bounded by SR-012. Drop windows are keyed only by peer name so a sender cannot grow the state (`src/cc_proxy/cmdlog.py:26-38`).
- **Fail closed on log errors.** A log write error stops the proxy loop; the line is written after the send, so a `forward` line always means the frame went to the FC socket (`src/cc_proxy/proxy.py:316-327`, `src/cc_proxy/proxy.py:265-279`).
- **Log file mode `0600`**, because it holds peer addresses and command history; an existing file keeps its mode (`src/cc_proxy/cmdlog.py:50-52`, `:156`).
- **Uplink only.** Downlink is relayed unfiltered in this slice (`src/cc_proxy/proxy.py:14-23`).
- **Pinned SITL toolchain.** PX4, the build container, pymavlink and the GitHub Actions are pinned (actions by full commit SHA) to match P3 (`.github/workflows/sitl.yml:7-15`, `:48`).

## Open edges

- **Policy not approved:** `policy.yaml:13` is `status: proposed`; VE-10 results do not count against approved values until it changes.
- **VE-10 not passed:** still needs the QGroundControl v5.1.5 check, real WireGuard, the hardened CC image and hardware (`docs/evidence/VE-10.md`, section "Remaining before VE-10 can pass"). VE-09 and VE-11 are not started.
- **Evidence page CI links:** the TODO at `docs/evidence/VE-10.md:20` to link the merge commit's CI runs and replace "pending CI". The unit test count on that page (114 passed) is from when it was written; a local macOS run of this commit gives 123 passed and 1 skipped (the `/dev/full` test).
- **Shared command bucket:** all commands from a peer share one `COMMAND_LONG` (or `COMMAND_INT`) bucket, so a flood of a harmless command can block an arm or return-to-launch command from the same peer (`src/cc_proxy/ratelimit.py:10-13`, `README.md`, section "Rate limits"). Per-command buckets are left for the owner to decide.
- **Spoofable peers without WireGuard:** peer lookup trusts the source IP (`src/cc_proxy/policy.py:85-99`).
- **Downlink fan-out:** any host inside a peer's AllowedIPs that gets one frame forwarded joins the 8-address downlink list and can push the real GCS off it (`src/cc_proxy/proxy.py:330-335`, `README.md`, section "Running the proxy").
- **Suppressed drops lose detail:** beyond 10 drop lines per peer per second, only a count is kept, and one sender can use up a peer's budget (`src/cc_proxy/cmdlog.py:40-41`, `README.md`, section "Command log (SR-013)").
- **One-command gap on a full disk:** a forwarded command whose log line fails is not logged before the loop stops (`src/cc_proxy/proxy.py:316-327`). Log rotation and shipping are out of scope.
- **Unpinned dependencies outside SITL:** `pyproject.toml:11-14` and the CI unit job (`.github/workflows/ci.yml:15-18`) install the latest pymavlink, pyyaml, pytest and ruff; only the SITL job pins pymavlink. The CI workflow also pins its GitHub Actions by tag (`actions/checkout@v4`, `actions/setup-python@v5` at `.github/workflows/ci.yml:11-12`), not by commit SHA as in `.github/workflows/sitl.yml:48`.
