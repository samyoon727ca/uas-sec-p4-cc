# VE-10 bench checklist

This walkthrough verifies the VE-10 bench checks for the MAVLink allowlist (SR-011), per-peer rate limits (SR-012) and command logging (SR-013) on PX4 v1.18.0-rc2, QGroundControl v5.1.5 and pymavlink 2.4.50. Use the P1 hosts, a Linux GCS laptop, an ARM64 Linux companion computer (CC) and a Pixhawk-class flight controller (FC), with an isolated wired GCS-to-CC underlay in place of P1's radio datalink. The reference wiring below uses a Pixhawk 6X TELEM2 port. Record the actual CC and FC board revisions in Step 1.

## Prerequisites

- Use a dedicated, already commissioned bench FC with PX4 v1.18.0-rc2, system/component `1/1`, an empty mission and no history of MAVLink signing key provisioning. The USB maintenance link and the MAVLink 2 TELEM2 link must already work. For the reference PX4 configuration, use `MAV_SYS_ID=1`, `MAV_PROTO_VER=2`, `MAV_1_CONFIG=102` (TELEM2), `MAV_1_MODE=2` (Onboard), `SER_TEL2_BAUD=921600` and `UXRCE_DDS_CFG=0`. Leave unused MAVLink instances disabled. No RC transmitter or receiver is used, so set `COM_RC_IN_MODE=1` (MAVLink manual control only) and use the QGC virtual joystick in Step 6. The vehicle must be ready to arm in Stabilized mode with its normal preflight checks and safety switch. Set up a bench-valid, synthetic takeoff-and-waypoint plan locally in QGC while disconnected. Use fictional lab coordinates supported by the bench GNSS setup and takeoff/waypoint relative altitudes of 10 m.
- Use a USB data cable for the FC maintenance shell, a bench power supply and the TELEM2-to-CC UART cable. Verify the pinout and logic levels against both board revisions. Connect ground, cross TX to RX and RX to TX and use the board's required flow-control wiring. Power the boards separately. The reference CC UART device is `/dev/ttyAMA0`. Substitute the actual device if different and give the operator access to it. Keep the PX4 source checkout at v1.18.0-rc2 at `~/PX4-Autopilot` on the USB maintenance host for its `Tools/mavlink_shell.py`.
- Use the same checkout of this repo on the CC and GCS. Do all downloads and installs before the run, while the hosts still have their normal network, then disconnect that network. Install the tools below from the repo root on each Ubuntu host. Use a fresh bench login on the GCS with no QGC parameter cache so the connection triggers a full download. The maintenance host can be the GCS with QGC closed for USB steps.

  ```sh
  sudo apt-get install python3-venv wireguard-tools iproute2 jq tcpdump rfkill
  python3 -m venv .venv
  .venv/bin/pip install -e . 'pymavlink==2.4.50' 'pyserial==3.5'
  .venv/bin/python -m pip show pymavlink
  ```

- On the CC, build and install mavlink-router from its upstream `v4` tag (Ubuntu does not package it). `--version` must report `v4`. Step 1 records the built commit.

  ```sh
  sudo apt-get install git meson ninja-build pkg-config gcc g++ systemd \
    $(apt-cache show systemd-dev >/dev/null 2>&1 && echo systemd-dev)
  git clone --branch v4 --depth 1 --recurse-submodules --shallow-submodules \
    https://github.com/mavlink-router/mavlink-router.git ~/mavlink-router
  meson setup ~/mavlink-router/build ~/mavlink-router
  ninja -C ~/mavlink-router/build
  sudo ninja -C ~/mavlink-router/build install
  git -C ~/mavlink-router rev-parse HEAD
  mavlink-routerd --version
  ```

- On the x86-64 GCS, download the QGroundControl **v5.1.5** AppImage from the upstream release. Compare the printed SHA-256 with the digest GitHub shows for this asset on the v5.1.5 release page and stop if they differ. Ubuntu 24.04 and later name the FUSE 2 package `libfuse2t64`, older releases `libfuse2`.

  ```sh
  sudo apt-get install libfuse2t64 || sudo apt-get install libfuse2
  mkdir -p ~/Applications
  curl -fL -o ~/Applications/QGroundControl-x86_64.AppImage \
    https://github.com/mavlink/qgroundcontrol/releases/download/v5.1.5/QGroundControl-x86_64.AppImage
  sha256sum ~/Applications/QGroundControl-x86_64.AppImage
  chmod +x ~/Applications/QGroundControl-x86_64.AppImage
  ```

- The bench replaces P1's radio datalink with an isolated wired underlay: one Ethernet cable directly from the GCS to the CC, with no switch and no other host on it. The P1 datalink radios stay unpowered and disconnected, and no step transmits RF (see Safety). Set the wired addresses below, substituting each host's wired interface name for `eth0`. Disconnect every other network on both hosts.

  ```sh
  # CC
  CC_LAN=eth0
  sudo ip address add 192.168.77.1/24 dev "$CC_LAN"
  sudo ip link set "$CC_LAN" up
  # GCS
  GCS_LAN=eth0
  sudo ip address add 192.168.77.2/24 dev "$GCS_LAN"
  sudo ip link set "$GCS_LAN" up
  ```

- Have the owner-provisioned WireGuard interfaces and the CC's ingress rules for the WireGuard listener ready. The CC is `10.8.0.1` on `wg0` (underlay UDP `51820` on `192.168.77.1`). The CC's GCS peer AllowedIPs are `10.8.0.2/32`. The GCS uses `10.8.0.2` on `wg0`, has the CC as its only peer and routes `10.8.0.1` to it through the tunnel. Reserve the unused `10.8.0.99` for Step 7. Leave the peer and its AllowedIPs in place throughout. On each host, bring up the pre-provisioned interface if it is down. On the GCS, point the CC peer at the wired underlay (this sets only the peer's endpoint).

  ```sh
  sudo wg-quick up wg0
  # GCS only
  sudo wg set wg0 peer "$(sudo wg show wg0 peers)" endpoint 192.168.77.1:51820
  ```

- Operate the CC from its local console or over SSH to `192.168.77.1`, never through `10.8.0.1`, so the tunnel carries only test traffic.

- WireGuard private keys stay in the root-only tunnel configuration or existing credential store on each endpoint. Any deployed MAVLink signing key stays on the FC's SD card (`/mavlink/mavlink-signing-key.bin`) and in its provisioned stores on the GCS, CC and maintenance station. Use the dedicated, unprovisioned bench FC above for this unsigned check. Keep all keys out of `evidence/` and git. Use the individual `wg show` fields below for evidence and leave configuration files and dumps in place.
- On each host, open the terminals needed for the steps and use Bash from the repo root. Check that the CC and GCS clocks agree in UTC. Set the same UTC run date in each terminal. Use a fresh date folder for the run and one fresh private scratch directory on the CC. Share the value of `BENCH` among the CC terminals for this run. In every terminal, including any opened later, also set `RUN_DATE` and `EVDIR` as below and `CC_LAN` (CC) or `GCS_LAN` (GCS) as above.

  ```sh
  umask 077
  date -u +%FT%TZ
  RUN_DATE=$(date -u +%F)
  EVDIR="$PWD/evidence/ve-10-bench/$RUN_DATE"
  mkdir -p "$EVDIR"
  # CC only, once per run
  BENCH=$(mktemp -d)
  printf '%s\n' "$BENCH"
  ```

- After the installs, turn off every radio on the GCS and CC (Wi-Fi, Bluetooth, WWAN) and check that each line of `rfkill list` shows `Soft blocked: yes`. Step 1 records the result. Leave them blocked until the run ends.

  ```sh
  sudo rfkill block all
  rfkill list
  ```

- Use the commands below in Step 1 to configure and start the CC UART bridge in its own terminal. Keep it running through Step 7. The UDP server listens at the exact `--fc` address and returns FC traffic from port `14580` to the source of the most recent proxy datagram. Leave the router's other endpoints and TCP server disabled.

  ```sh
  CC_UART=/dev/ttyAMA0
  mkdir "$BENCH/router.d"
  cat > "$BENCH/router.conf" <<EOF
  [General]
  TcpServerPort = 0

  [UartEndpoint fc]
  Device = $CC_UART
  Baud = 921600

  [UdpEndpoint proxy]
  Mode = Server
  Address = 127.0.0.1
  Port = 14580
  EOF
  mavlink-routerd -c "$BENCH/router.conf" -d "$BENCH/router.d" \
    2>&1 | tee "$EVDIR/step1-router.log"
  ```

- In the CC proxy terminal, define this launcher. Start a fresh instance when a step says `run_proxy`, wait for its `listening on` line in the named log, and stop it with Ctrl-C in that terminal when the step says to read counters. The proxy handles Ctrl-C, writes its final counters and exits, and the function then writes its end marker. Each instance writes its own private command log, `$BENCH/<step>-commands.jsonl`, and brackets its log with UTC epoch start and end markers that Step 7 uses to check the command log.

  ```sh
  run_proxy() {
    printf 'run_proxy start %s\n' "$(date -u +%s)" > "$EVDIR/$1-proxy.log"
    .venv/bin/cc-proxy --policy policy.yaml --listen 10.8.0.1:14550 \
      --fc 127.0.0.1:14580 --command-log "$BENCH/$1-commands.jsonl" -v \
      >> "$EVDIR/$1-proxy.log" 2>&1
    printf 'run_proxy end %s\n' "$(date -u +%s)" >> "$EVDIR/$1-proxy.log"
  }
  ```

## Evidence folder convention

Save each file as `evidence/ve-10-bench/<YYYY-MM-DD>/stepN-<name>.<ext>`. Use the run date in every terminal and gather the CC, GCS and USB-maintenance captures under that same date in Foreman.

## Safety

Remove propellers for every step. Keep the FC disarmed except during the explicit arm/disarm action in Step 6. Keep the frame secured and a physical motor power cutoff within reach. Use the normal arming checks, keep the throttle at minimum and disarm immediately after observing the armed state. Cut motor power if disarm fails.

Nothing on the bench transmits RF. The P1 datalink radios, any telemetry radio on the FC and any RC transmitter or receiver stay unpowered and disconnected for the whole run. Wi-Fi, Bluetooth and WWAN on the GCS and CC stay blocked with `rfkill`. The only GCS-to-CC link is the wired underlay, and the GNSS receiver only receives. If a radio is found powered, power the bench down and record **blocked**.

No step burns fuses or erases anything. Step 6 stores only the synthetic mission on the empty bench FC and never starts it. The `SETUP_SIGNING` probe carries a synthetic all-zero field and runs only on the dedicated FC that has never held a signing key. Stop if the FC has a signing key or its provisioning history is unknown.

## Step 1: Identify the policy and prove the bench wiring

1. With the bench powered down, check the wiring and photograph the CC UART-to-TELEM2 connection and propeller-free bench.
2. Power and start the prerequisite processes. On the CC, confirm `policy.yaml` shows `gcs-primary` with `allowed_ips: [10.8.0.2/32]` and record the build and policy metadata. Fill in the actual hardware model and revisions in the recorded notes.

   ```sh
   {
     git rev-parse HEAD
     sha256sum policy.yaml
     sed -n '/^status:/p; /^  - name: gcs-primary$/,+1p' policy.yaml
     mavlink-routerd --version
     git -C ~/mavlink-router rev-parse HEAD
     rfkill list
     ip -4 -br address show "$CC_LAN" wg0
     sudo wg show wg0 allowed-ips | awk '{$1="(peer)"; print}'
   } | tee "$EVDIR/step1-policy-and-peer.log"
   ```

3. On the GCS, check that the route picks `wg0` with source `10.8.0.2`.

   ```sh
   {
     ip -4 route get 10.8.0.1
     ip -4 -br address show "$GCS_LAN" wg0
     sudo wg show wg0 endpoints | awk '{$1="(peer)"; print}'
     rfkill list
     sha256sum ~/Applications/QGroundControl-x86_64.AppImage
   } | tee "$EVDIR/step1-gcs-route.log"
   ```

4. On the CC, run `run_proxy step1`. In another CC terminal run `ss -lun | tee -a "$EVDIR/step1-policy-and-peer.log"` and verify `10.8.0.1:14550` and `127.0.0.1:14580` are listening. Stop the proxy with Ctrl-C.

**Expected result:** The UART bridge opens at `921600`, both UDP listeners are at the stated addresses, and the CC peer's AllowedIPs match the `gcs-primary` policy entry. The router reports `v4`, the GCS peer endpoint is `192.168.77.1:51820`, the GCS route to `10.8.0.1` uses `wg0`, every `rfkill` entry on both hosts is soft blocked and the AppImage SHA-256 matches the release digest. A powered radio or an unblocked `rfkill` entry is **blocked**. The log records the checkout, policy `status` and SHA-256. A `proposed` status permits a bench walkthrough and blocks final VE-10 sign-off under the Pass rule.

- **Photo capture point:** The FC and CC wiring and the propeller-free bench. Save as `step1-wiring.png`.
- **Log capture point:** The router startup output and serial/UDP endpoints. Save as `step1-router.log`.
- **Log capture point:** The metadata, UDP listeners and redacted CC AllowedIPs, with the CC and FC board revisions. Save as `step1-policy-and-peer.log`.
- **Log capture point:** The GCS route to the CC tunnel address, underlay endpoint, radio state and QGC AppImage SHA-256. Save as `step1-gcs-route.log`.
- **Log capture point:** The proxy startup and shutdown counters. Save as `step1-proxy.log`.

## Step 2: Observe a direct USB shell response

1. With QGC closed, plug the FC USB cable into the maintenance host and check the USB serial device. Use `/dev/ttyACM0` below or substitute the actual device. Start the direct shell and record the terminal session.

   ```sh
   script -q -f -c 'MAVLINK20=1 .venv/bin/python ~/PX4-Autopilot/Tools/mavlink_shell.py /dev/ttyACM0' \
     "$EVDIR/step2-usb-baseline.log"
   ```

2. At the `nsh>` prompt, run `ver all`, then `ver git` (the same read-only shell request used in Step 3). Run `mavlink status` to identify the TELEM2 serial instance and the USB instance. Exit the shell to close the recording.

**Expected result:** PX4 reports v1.18.0-rc2 (git revision `6d1773f4c1ca7d218074ea71a26f05abd46e2bf1`) and the expected board. The USB path returns the `ver git` output in under five seconds, proving the FC answers `SERIAL_CONTROL` directly. The TELEM2 instance shows serial transport at `921600` and MAVLink version 2. If the shell or TELEM2 instance is missing, record **blocked** with the evidence and stop.

- **Log capture point:** The direct shell response, firmware and both MAVLink instances. Save as `step2-usb-baseline.log`.

## Step 3: Drop each SR-011 exclusion before the UART

1. On the CC run `run_proxy step3`. In a second CC terminal, start the loopback capture below before sending. This records only datagram metadata on the proxy-to-router direction.

   ```sh
   sudo tcpdump -l -tttt -ni lo 'udp dst port 14580 and dst host 127.0.0.1' \
     2>&1 | tee -i "$EVDIR/step3-egress.log"
   ```

2. On the USB maintenance host, reopen the shell using Step 2's command with `step3-radio.log` as the recording name. Run `listener radio_status` for a baseline. Run the sender on the GCS with QGC closed. `--observe 5` sends a GCS heartbeat to open the proxy's downlink and then watches FC replies for five seconds after the probes.

   ```sh
   set -o pipefail
   .venv/bin/python tools/ve10_bench.py --target 10.8.0.1:14550 excluded --type all --observe 5 \
     2>&1 | tee "$EVDIR/step3-sender.log"
   ```

3. On the USB shell, run `listener radio_status` again and compare `rxerrors` and `fix` across instances with the sender's `rxerrors` and `fixed`. A topic reported as never published also shows no report. End the USB recording. Stop `tcpdump` and then the proxy with Ctrl-C and read the proxy counters.

**Expected result:** Each of `SERIAL_CONTROL`, `FILE_TRANSFER_PROTOCOL`, `SETUP_SIGNING`, `RADIO_STATUS`, `ADSB_VEHICLE` and `COLLISION` has one `excluded message … (SR-011)` drop and zero forwards, with all six drops attributed to `gcs-primary`. The loopback capture sees only the sender's one allowed GCS heartbeat (21 UDP payload bytes) and reports zero packets dropped by the kernel. The sender observes one or more FC heartbeats, zero shell replies, zero FTP ListDirectory ACK/NAK replies and no ADS-B echo with the probe ICAO address. The USB listener shows no probe radio marker. `SETUP_SIGNING` and `COLLISION` are verified at egress only: the proxy drop and the loopback capture show they never reach the UART bridge. There is no FC-side check for either. `COLLISION` has no PX4 v1.18.0-rc2 receive handler. The probe's all-zero `SETUP_SIGNING` would leave the never-provisioned FC's heartbeats unsigned even if PX4 received and handled it. So the sender's `signed_fc_heartbeats` count is informational and does not show FC receipt or handling. Record "SETUP_SIGNING FC-side: not verified, egress only" in the step notes. If an exclusion is forwarded or produces a reaction, record **fail** with the evidence and do not retry.

- **Log capture point:** The six transmitted probes and five-second observation summary. Save as `step3-sender.log`.
- **Log capture point:** The CC loopback egress capture and its packet summary. Save as `step3-egress.log`.
- **Log capture point:** The USB `listener radio_status` output before and after the probes. Save as `step3-radio.log`.
- **Log capture point:** The six SR-011 drops and allowed heartbeat in the final proxy counters. Save as `step3-proxy.log`.

## Step 4: Receive the approved command ACK through the tunnel

1. On the CC run `run_proxy step4`.
2. On the GCS, send the allowlisted `MAV_CMD_REQUEST_MESSAGE` for `AUTOPILOT_VERSION`.

   ```sh
   set -o pipefail
   .venv/bin/python tools/ve10_bench.py --target 10.8.0.1:14550 approved \
     2>&1 | tee "$EVDIR/step4-sender.log"
   ```

3. Stop the proxy with Ctrl-C on the CC.

**Expected result:** A `COMMAND_ACK` from FC `1/1` for `MAV_CMD_REQUEST_MESSAGE` returns `MAV_RESULT_ACCEPTED` within five seconds. The proxy records one `COMMAND_LONG` forward for `gcs-primary` and no drops. Record **fail** with evidence and stop if this positive control fails.

- **Log capture point:** The command and matching accepted ACK. Save as `step4-sender.log`.
- **Log capture point:** The proxy forward count. Save as `step4-proxy.log`.

## Step 5: Bound PARAM_REQUEST_READ forwarding and compare UART receive rate

1. On the CC run `run_proxy step5`. Keep QGC closed and leave the proxy idle until the flood starts so the bucket is full. The checked-in policy resolves `PARAM_REQUEST_READ` to `rates.default` (`rate=10` messages/s, `burst=20`). If rehearsing a separately approved revision with different values, use its loaded rate in `--rate` and substitute its values in the calculations.
2. Start the USB maintenance shell recording from Step 2 with `step5-uart-rate.log` as the recording name. At the prompt run `mavlink status` and record the `rx` rate in B/s from the `921600` TELEM2 instance before the flood.
3. On the GCS, start the flood at 50 messages/s for four seconds. At about three seconds into the flood, run `mavlink status` again on the USB shell and record the `rx` rate from TELEM2. Run it a third time two seconds after the sender finishes to record the return to idle. Exit the shell to close the recording.

   ```sh
   set -o pipefail
   .venv/bin/python tools/ve10_bench.py --target 10.8.0.1:14550 \
     flood --type PARAM_REQUEST_READ --rate 10 --factor 5 --seconds 4 \
     2>&1 | tee "$EVDIR/step5-sender.log"
   .venv/bin/python tools/ve10_bench.py stats-hint
   ```

4. On the CC stop the proxy with Ctrl-C. From the sender summary and counters record `sent`, `t` (`elapsed_seconds`), `forwarded`, `rate_limited` and `floor(rate * t + burst)` in the step notes.

**Expected result:** The sender transmits 200 requests. `forwarded` is positive and at most `floor(10 * t + 20)` (60 for `t=4.0` s). The rest are `rate_limited` drops attributed to `gcs-primary`, with no other uplink. The TELEM2 `rx` rate rises above its idle baseline while the flood is active and returns to idle after it. Cross-check the steady rise against `10 * 16 = 160 B/s` (about 80 to 240 B/s above idle allowing for the shell sampling window), well below the unfiltered `50 * 16 = 800 B/s`. Each request is 16 bytes, as shown by the sender. If the sample missed the active window or includes other uplink traffic, record **blocked** with the evidence. If the counters exceed the bound or a clean sample disagrees with the limited rate, record **fail**.

- **Log capture point:** The paced sends and measured duration. Save as `step5-sender.log`.
- **Log capture point:** The three annotated `mavlink status` samples for TELEM2, with the USB instance visible. Save as `step5-uart-rate.log`.
- **Log capture point:** The forwarded and rate-limited counts. Save as `step5-proxy.log`.

## Step 6: Validate the QGroundControl allowlist

1. Disconnect the FC USB data cable from the maintenance host so the only GCS link is the tunnel. Run `run_proxy step6` on the CC. Launch QGC v5.1.5 on the GCS.

   ```sh
   "$HOME/Applications/QGroundControl-x86_64.AppImage"
   ```

2. In **Application Settings → General → AutoConnect** disable automatic links, including UDP and Pixhawk. In **Application Settings → Fly View**, enable **Virtual Joystick** so QGC supplies the manual control input that `COM_RC_IN_MODE=1` expects. In **Application Settings → Comm Links → Add**, name the link `VE-10 WG`, select **UDP**, set **Listening Port** to `14550`, add server address `10.8.0.1:14550`, save, select `VE-10 WG` and click **Connect**. Capture the QGC version and link settings.
3. Wait for the vehicle to connect and the initial parameter download to complete. Open **Vehicle Setup → Parameters** and verify it shows the FC's parameter groups and values with no incomplete-download warning.
4. In **Plan**, open the synthetic bench plan and click **Upload**. Wait for the upload to finish. Use **Plan → File → Download** to download the plan from the vehicle. Verify the downloaded takeoff and waypoint match the uploaded item count, coordinates and relative altitudes. Keep the FC disarmed and leave the plan stored.
5. In **Fly**, use the flight mode selector to change from the current mode to **Stabilized**. Start in another available disarmed mode, such as **Altitude**, if the FC was already in Stabilized. Verify the mode label changes and the FC is still disarmed.
6. Verify **props off**, normal arming checks clear and throttle at minimum. In **Fly**, use the vehicle status menu to select **Arm** and confirm with the slider if prompted. Observe **Armed**, capture the state and immediately select **Disarm** and confirm. Verify **Disarmed**. Stop the run and cut motor power if disarm fails.
7. Disconnect `VE-10 WG` in **Comm Links**, then stop the proxy with Ctrl-C. Review its `not in allowlist` and SR-011 drops against the operation that was active. Use the command ID and name in `$BENCH/step6-commands.jsonl` to identify command drops. Record any required message or command that was blocked as an **allowlist gap**, with its name, affected operation and proxy reason. For any allowlist drop during a successful operation, record the dropped name and the observed completion or fallback in the step notes.

**Expected result:** QGC connects through `VE-10 WG`, completes the full parameter download, uploads and downloads the matching mission, switches to Stabilized and arms and disarms. The proxy forwards at least two `MAV_CMD_COMPONENT_ARM_DISARM` commands, which Step 7 checks in the command log. The proxy shows no `not in allowlist` or SR-011 drop for traffic needed by any of these operations. A needed message or command dropped by policy is a **fail** with the gap recorded by name.

- **Screenshot capture point:** The QGC About/version screen. Save as `step6-version.png`.
- **Screenshot capture point:** The `VE-10 WG` UDP endpoint and listening port. Save as `step6-link.png`.
- **Screenshot capture point:** The connected vehicle with the completed parameter list. Save as `step6-parameters.png`.
- **Screenshot capture point:** The synthetic mission after upload, with the item list and no upload pending. Save as `step6-mission-upload.png`.
- **Screenshot capture point:** The matching downloaded mission. Save as `step6-mission-download.png`.
- **Screenshot capture point:** The Fly view showing Stabilized while disarmed. Save as `step6-mode.png`.
- **Screenshot capture point:** The Fly view showing Armed, captured immediately before disarming. Save as `step6-arm.png`.
- **Screenshot capture point:** The Fly view after disarm. Save as `step6-disarm.png`.
- **Log capture point:** The QGC session proxy drops and final counters. Save as `step6-proxy.log`.

## Step 7: Verify WireGuard source enforcement and command attribution

1. Keep QGC closed. On the CC run `run_proxy step7`. Start the four captures below, each in its own terminal, before the GCS sends. The outer captures print encrypted WireGuard transport data packets (message type 4, keepalives excluded) in hex. In each hex dump the `0x0020:` line holds bytes 32 to 47 of the IP packet: the receiver index, the per-packet counter and the first ciphertext bytes. That line is unique per packet and is identical at both ends of the wired underlay.

   ```sh
   # CC terminal: encrypted packets arriving on the wired underlay
   sudo env TZ=UTC tcpdump -Q in -l -tttt -x -ni "$CC_LAN" \
     'udp dst port 51820 and udp[8:4] = 0x04000000 and udp[4:2] > 40' \
     2>&1 | tee -i "$EVDIR/step7-wireguard-outer.log"
   # CC terminal: decrypted datagrams for the proxy
   sudo env TZ=UTC tcpdump -l -tttt -ni wg0 'udp dst port 14550' \
     2>&1 | tee -i "$EVDIR/step7-wireguard-inner.log"
   # GCS terminal: encrypted packets leaving on the wired underlay
   sudo env TZ=UTC tcpdump -Q out -l -tttt -x -ni "$GCS_LAN" \
     'udp dst port 51820 and udp[8:4] = 0x04000000 and udp[4:2] > 40' \
     2>&1 | tee -i "$EVDIR/step7-gcs-outer.log"
   # GCS terminal: every plaintext packet entering the tunnel towards the CC
   sudo env TZ=UTC tcpdump -Q out -l -tttt -ni wg0 'dst host 10.8.0.1' \
     2>&1 | tee -i "$EVDIR/step7-gcs-inner.log"
   ```

2. On the CC, record the peer's redacted WireGuard state before the GCS sends.

   ```sh
   wg_state() {
     date -u +%FT%TZ
     for field in allowed-ips latest-handshakes transfer; do
       printf '%s\n' "$field"
       sudo wg show wg0 "$field" | awk '{$1="(peer)"; print}'
     done
   }
   wg_state | tee "$EVDIR/step7-wireguard.log"
   ```

3. On the GCS, run the block below as written. It sends a `COLLISION` pre-control from `10.8.0.2`, then the approved command from the out-of-range `10.8.0.99` through `wg0`, then the approved command from `10.8.0.2` as the post-control. The pre-control is dropped by policy, so the proxy has no downlink address and the GCS sends nothing else into the tunnel while the out-of-range probe is in flight. The expected rejection is a logged send followed by an ACK timeout. The temporary `10.8.0.99/32` address is removed before the post-control, and the exit trap removes it if the block stops early.

   ```sh
   set -o pipefail
   (
     set -e
     bench() {
       .venv/bin/python tools/ve10_bench.py --target 10.8.0.1:14550 --source "$@"
     }
     bench 10.8.0.2 excluded --type COLLISION
     sleep 2
     sudo ip address add 10.8.0.99/32 dev wg0
     trap 'sudo ip address del 10.8.0.99/32 dev wg0' EXIT
     ip -4 route get 10.8.0.1 from 10.8.0.99
     if bench 10.8.0.99 approved; then
       echo 'FAIL: the out-of-range source received an accepted ACK'
       exit 1
     fi
     sudo ip address del 10.8.0.99/32 dev wg0
     trap - EXIT
     sleep 2
     bench 10.8.0.2 approved
   ) 2>&1 | tee "$EVDIR/step7-sender.log"
   ```

4. On the CC, run `wg_state | tee -a "$EVDIR/step7-wireguard.log"`. Stop all four captures, then stop the proxy with Ctrl-C.
5. Identify the out-of-range packet at the GCS. In `step7-gcs-inner.log` the first three packets must be, in order: `10.8.0.2` to `10.8.0.1.14550` `UDP, length 13` (pre-control), `10.8.0.99` to `10.8.0.1.14550` `UDP, length 44` (probe) and `10.8.0.2` to `10.8.0.1.14550` `UDP, length 44` (post-control), at the sender log's send times. In `step7-gcs-outer.log` the first three packets must be `UDP, length 80`, `112` and `112` at the same times. The second outer packet is the probe. Copy its `0x0020:` line into the step notes.
6. Find the probe at the CC. Search `step7-wireguard-outer.log` for that exact `0x0020:` line, for example with `grep -F -B2 '<copied line>'`. It must appear exactly once, as an arriving `UDP, length 112` packet. In `step7-wireguard-inner.log` check that only the pre-control and post-control arrived, both from `10.8.0.2`.
7. Check every command the proxy forwarded in Steps 1 and 3 to 7, including QGC's. For each proxy instance, the check takes the `COMMAND_LONG (76)` and `COMMAND_INT (75)` forwarded counts and the start and end markers from its proxy log. It requires the instance's command log to have exactly that many `forward` records. Each record must come from `10.8.0.2` with peer `gcs-primary` and a UTC `ts` inside the instance's run. Steps 1, 3 and 5 must have no forwards, Steps 4 and 7 exactly one `MAV_CMD_REQUEST_MESSAGE` each and Step 6 at least two `MAV_CMD_COMPONENT_ARM_DISARM`. Run it on the CC. It prints one line per step and finally `true`, and exits successfully only then.

   ```sh
   set -o pipefail
   STEPS='step1 step3 step4 step5 step6 step7'
   for s in $STEPS; do
     jq -c --arg step "$s" '{step: $step} + .' "$BENCH/$s-commands.jsonl"
   done > "$EVDIR/step7-commands.log"
   for s in $STEPS; do
     awk -v step="$s" '
       /^run_proxy start [0-9]+$/ { start = $3 }
       /^run_proxy end [0-9]+$/ { end = $3 }
       /^uplink forwarded:$/ { f = 1; seen = 1; next }
       /^uplink dropped:$/ { f = 0 }
       f && /^  COMMAND_(LONG \(76\)|INT \(75\)): [0-9]+$/ { n += $NF }
       END {
         if (seen && start != "" && end != "")
           printf "{\"step\":\"%s\",\"start\":%d,\"end\":%d,\"forwarded\":%d}\n", step, start, end, n
       }' "$EVDIR/$s-proxy.log"
   done > "$BENCH/proxy-counts.jsonl"
   jq -nce --slurpfile counts "$BENCH/proxy-counts.jsonl" \
     --slurpfile log "$EVDIR/step7-commands.log" '
     def ts_in($c):
       (.ts | type == "string")
       and (.ts | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\\.[0-9]{6}Z$"))
       and ((.ts | sub("\\.[0-9]+Z$"; "Z") | fromdateiso8601) as $t
            | $t >= $c.start and $t <= $c.end);
     def named($f; $name): [$f[] | select(.command.name == $name)] | length;
     [ $counts[] as $c
       | [$log[] | select(.step == $c.step and .action == "forward")] as $f
       | { step: $c.step, proxy_forwarded: $c.forwarded, log_forwarded: ($f | length),
           ok: (($f | length) == $c.forwarded
             and all($f[]; .peer == "gcs-primary"
               and (.src | startswith("10.8.0.2:")) and ts_in($c))
             and (if $c.step == "step6" then named($f; "MAV_CMD_COMPONENT_ARM_DISARM") >= 2
                  elif $c.step == "step4" or $c.step == "step7"
                  then ($f | length) == 1 and named($f; "MAV_CMD_REQUEST_MESSAGE") == 1
                  else ($f | length) == 0 end)) } ]
     | (.[], ([.[].step] == ["step1", "step3", "step4", "step5", "step6", "step7"]
              and all(.[]; .ok)))
   ' | tee "$EVDIR/step7-command-check.log"
   ```

**Expected result:** The pre-control is dropped as `excluded message COLLISION (SR-011)` for `gcs-primary`, and the post-control is ACKed with `MAV_RESULT_ACCEPTED`. The out-of-range `10.8.0.99` probe is sent once, leaves the GCS as one encrypted packet, arrives at the CC with the same `0x0020:` line, and the sender times out. The CC `wg0` capture has exactly two uplink packets, both from `10.8.0.2`. The proxy has exactly one `COMMAND_LONG` forward and one `COLLISION` drop for `gcs-primary`, no `unknown_peer` drop and no `step7` command log record from `10.8.0.99`. `wg show` confirms the live peer and unchanged `10.8.0.2/32` AllowedIPs. The command check prints `ok: true` for all six steps and ends with `true`. If the out-of-range source reaches `wg0` or the proxy, record **fail** with the evidence and do not retry. If the command check prints `false`, record **fail**. Record **blocked** with the evidence if the probe cannot be told apart: the GCS captures show any other packet between the pre-control and post-control, the packet order or lengths differ from action 5, or its `0x0020:` line is not found exactly once at the CC. Also record **blocked** if a control is missing or a proxy log lacks its counters or markers.

- **Log capture point:** The WireGuard field values before and after the sends. Save as `step7-wireguard.log`.
- **Log capture point:** The CC underlay hex dump of the arriving WireGuard transport packets. Save as `step7-wireguard-outer.log`.
- **Log capture point:** The two allowed datagrams on the CC WireGuard interface. Save as `step7-wireguard-inner.log`.
- **Log capture point:** The GCS underlay hex dump of the departing WireGuard transport packets. Save as `step7-gcs-outer.log`.
- **Log capture point:** The three plaintext packets the GCS sent into the tunnel. Save as `step7-gcs-inner.log`.
- **Log capture point:** The pre-control, the out-of-range route, send and timeout, and the post-control ACK. Save as `step7-sender.log`.
- **Log capture point:** The isolated proxy counters for the source enforcement check. Save as `step7-proxy.log`.
- **Log capture point:** The step-tagged command log records for all proxy instances in this run. Save as `step7-commands.log`.
- **Log capture point:** The per-step forward count, peer and timestamp check. Save as `step7-command-check.log`.

## Sign-off

| Step | Result | Operator | Date | Evidence file | Notes |
| --- | --- | --- | --- | --- | --- |
| 1: Identify the policy and prove the bench wiring | | | | | |
| 2: Observe a direct USB shell response | | | | | |
| 3: Drop each SR-011 exclusion before the UART | | | | | |
| 4: Receive the approved command ACK through the tunnel | | | | | |
| 5: Bound PARAM_REQUEST_READ forwarding and compare UART receive rate | | | | | |
| 6: Validate the QGroundControl allowlist | | | | | |
| 7: Verify WireGuard source enforcement and command attribution | | | | | |

## Pass rule

Record a bench pass only when all seven rows pass with their evidence, the FC finishes disarmed, and every operation in Step 6 completes with no allowlist gap. For VE-10 sign-off the owner must have approved the exact policy used in the run (`status: approved`, matching recorded SHA-256). Treat a run on a proposed policy as rehearsal evidence and use the approved policy for the sign-off run.
