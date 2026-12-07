"""Run the bench sender CLI against the real proxy and a UDP FC stand-in."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from pymavlink.dialects.v20 import common as mav2
from test_proxy_loopback import assert_silent, make_rig, wait_until

from cc_proxy.proxy import RATE_LIMITED

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "ve10_bench.py"
EXCLUDED = (
    "SERIAL_CONTROL", "FILE_TRANSFER_PROTOCOL", "SETUP_SIGNING", "RADIO_STATUS",
    "ADSB_VEHICLE", "COLLISION",
)


def cli(proxy, *args):
    host, port = proxy.listen_address
    return [sys.executable, str(SCRIPT), "--target", f"{host}:{port}", *args]


def records(stdout):
    entries = [json.loads(line) for line in stdout.splitlines()]
    for entry in entries:
        assert entry["ts"].endswith("Z")
        assert datetime.fromisoformat(entry["ts"].replace("Z", "+00:00")).utcoffset() is not None
    return entries


@pytest.mark.parametrize("name", ("all", "FILE_TRANSFER_PROTOCOL"))
def test_excluded(name):
    expected = EXCLUDED if name == "all" else (name,)
    with make_rig() as (proxy, _, fc):
        result = subprocess.run(cli(proxy, "excluded", "--type", name),
                                check=True, capture_output=True, text=True, timeout=5)
        sent = records(result.stdout)
        assert [entry["msg"] for entry in sent] == list(expected)
        assert all(entry["event"] == "send" for entry in sent)
        wait_until(lambda: sum(proxy.stats().dropped.values()) >= len(expected))
        assert_silent(fc)
        stats = proxy.stats()
        assert stats.forwarded == {}
        assert stats.dropped == {
            (getattr(mav2, f"MAVLINK_MSG_ID_{name}"), f"excluded message {name} (SR-011)"): 1
            for name in expected
        }


def test_excluded_observation_opens_downlink():
    with make_rig() as (proxy, _, fc):
        command = cli(proxy, "excluded", "--type", "SERIAL_CONTROL", "--observe", "1")
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as sender:
            try:
                heartbeat, fc_path = fc.recvfrom(65535)
                assert mav2.MAVLink(None).parse_char(heartbeat).get_type() == "HEARTBEAT"
                reply = mav2.MAVLink_heartbeat_message(2, 12, 0, 0, 4, 3).pack(
                    mav2.MAVLink(None, srcSystem=1, srcComponent=1),
                )
                fc.sendto(reply, fc_path)
                stdout, _ = sender.communicate(timeout=5)
            finally:
                if sender.poll() is None:
                    sender.kill()
            assert sender.returncode == 0, stdout
        gcs_heartbeat, probe, observation = records(stdout)
        assert heartbeat == bytes.fromhex(gcs_heartbeat["frame_hex"])
        assert probe["msg"] == "SERIAL_CONTROL"
        assert observation["event"] == "observation"
        assert observation["fc_heartbeats"] == 1
        assert observation["signed_fc_heartbeats"] == observation["matching_replies"] == 0
        assert_silent(fc)
        assert proxy.stats().forwarded == {mav2.MAVLINK_MSG_ID_HEARTBEAT: 1}
        assert proxy.stats().dropped == {
            (mav2.MAVLINK_MSG_ID_SERIAL_CONTROL, "excluded message SERIAL_CONTROL (SR-011)"): 1,
        }


def test_approved_arrives_byte_for_byte_and_ack_returns():
    command = mav2.MAV_CMD_REQUEST_MESSAGE
    expected = mav2.MAVLink_command_long_message(
        1, 1, command, 0, mav2.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0,
    ).pack(mav2.MAVLink(None, srcSystem=255, srcComponent=190))
    with make_rig() as (proxy, _, fc):
        with subprocess.Popen(cli(proxy, "approved"), stdout=subprocess.PIPE, text=True) as sender:
            try:
                received, fc_path = fc.recvfrom(65535)
                ack = mav2.MAVLink_command_ack_message(
                    command, mav2.MAV_RESULT_ACCEPTED, target_system=255, target_component=190,
                ).pack(mav2.MAVLink(None, srcSystem=1, srcComponent=1))
                fc.sendto(ack, fc_path)
                stdout, _ = sender.communicate(timeout=7)
            finally:
                if sender.poll() is None:
                    sender.kill()
            assert sender.returncode == 0, stdout
        sent, reply = records(stdout)
        assert sent["event"] == "send"
        assert received == bytes.fromhex(sent["frame_hex"]) == expected
        assert reply["event"] == "reply"
        assert reply["result"] == "MAV_RESULT_ACCEPTED"
        assert proxy.stats().forwarded == {mav2.MAVLINK_MSG_ID_COMMAND_LONG: 1}
        assert proxy.stats().dropped == {}


def test_flood_is_rate_limited():
    msgid = mav2.MAVLINK_MSG_ID_PARAM_REQUEST_READ
    with make_rig() as (proxy, _, fc):
        rate = proxy.policy.rate_for(msgid)
        result = subprocess.run(
            cli(proxy, "flood", "--type", "PARAM_REQUEST_READ", "--rate", str(rate.rate),
                "--factor", "5", "--seconds", "4"),
            check=True, capture_output=True, text=True, timeout=10,
        )
        *sent, summary = records(result.stdout)
        total = int(rate.rate * 5 * 4)
        assert summary["event"] == "flood_summary"
        assert summary["sent"] == len(sent) == total
        assert summary["send_rate"] == rate.rate * 5
        assert all(entry["event"] == "send" and entry["msg"] == "PARAM_REQUEST_READ"
                   for entry in sent)

        def accounted():
            stats = proxy.stats()
            return sum(stats.forwarded.values()) + sum(stats.dropped.values()) == total

        wait_until(accounted)
        stats = proxy.stats()
        forwarded = stats.forwarded[msgid]
        assert 0 < forwarded <= rate.rate * summary["elapsed_seconds"] + rate.burst
        assert stats.dropped == {(msgid, RATE_LIMITED): total - forwarded}
        assert stats.dropped[(msgid, RATE_LIMITED)] > 0
        allowed = {bytes.fromhex(entry["frame_hex"]) for entry in sent}
        for _ in range(forwarded):
            assert fc.recvfrom(65535)[0] in allowed
        assert_silent(fc)


def test_stats_hint_sends_nothing():
    with make_rig() as (proxy, _, fc):
        result = subprocess.run(cli(proxy, "stats-hint"), check=True, capture_output=True,
                                text=True, timeout=5)
        assert "Ctrl-C or SIGTERM" in result.stdout
        assert "forwarded and dropped" in result.stdout
        assert_silent(fc)
        assert proxy.stats().forwarded == proxy.stats().dropped == {}
