#!/usr/bin/env python3
"""Send fixed VE-10 MAVLink 2 probes to the bench proxy over UDP."""

import argparse
import json
import math
import random
import socket
import struct
import time
from datetime import datetime, timezone

from pymavlink.dialects.v20 import common as mav2

EXCLUDED = (
    "SERIAL_CONTROL", "FILE_TRANSFER_PROTOCOL", "SETUP_SIGNING", "RADIO_STATUS",
    "ADSB_VEHICLE", "COLLISION",
)
PARAM_TYPE = "PARAM_REQUEST_READ"
PARAM_RATE = 10.0  # policy.yaml rates.default
SOURCE_SYSTEM = 255
SOURCE_COMPONENT = mav2.MAV_COMP_ID_MISSIONPLANNER
APPROVED_COMMAND = mav2.MAV_CMD_REQUEST_MESSAGE
FTP_LIST_DIRECTORY = 3
ACK_TIMEOUT = 5.0


def udp_target(value):
    host, sep, port = value.rpartition(":")
    if not sep or not host or ":" in host or not port.isascii() or not port.isdecimal():
        raise argparse.ArgumentTypeError("expected an IPv4 host:port")
    if not 1 <= int(port) <= 65535:
        raise argparse.ArgumentTypeError("port must be in 1..65535")
    return host, int(port)


def mavlink_id(value):
    number = int(value)
    if not 1 <= number <= 255:
        raise argparse.ArgumentTypeError("MAVLink ID must be in 1..255")
    return number


def positive_float(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("expected a finite number greater than zero")
    return number


def log(event, **fields):
    ts = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    print(json.dumps({"ts": ts, "event": event, **fields}), flush=True)


def send(sock, mav, message):
    frame = message.pack(mav)
    sock.send(frame)
    mav.seq = (mav.seq + 1) % 256
    log("send", destination=sock.getpeername(), source=sock.getsockname(),
        msg=message.get_type(), fields=str(message), bytes=len(frame), frame_hex=frame.hex())


def excluded_message(name, system, component):
    if name == "SERIAL_CONTROL":
        line = b"ver git\n"
        return mav2.MAVLink_serial_control_message(
            mav2.SERIAL_CONTROL_DEV_SHELL,
            mav2.SERIAL_CONTROL_FLAG_RESPOND | mav2.SERIAL_CONTROL_FLAG_EXCLUSIVE,
            0, 0, len(line), list(line.ljust(70, b"\0")),
        )
    if name == "FILE_TRANSFER_PROTOCOL":
        # Sequence, session, opcode, size, req_opcode, burst_complete, padding, offset.
        header = struct.pack("<HBBBBBBI", random.randrange(65536), 0, FTP_LIST_DIRECTORY,
                             1, 0, 0, 0, 0)
        return mav2.MAVLink_file_transfer_protocol_message(
            0, system, component, list((header + b"/").ljust(251, b"\0")),
        )
    if name == "SETUP_SIGNING":
        # The checklist uses a never-provisioned FC. This fixture carries no key.
        return mav2.MAVLink_setup_signing_message(system, component, [0] * 32, 0)
    if name == "RADIO_STATUS":
        # Use a full TX buffer allowance and unique uORB markers for observation.
        return mav2.MAVLink_radio_status_message(
            0, 0, 100, 0, 0, random.randrange(1, 65536), random.randrange(1, 65536),
        )
    if name == "ADSB_VEHICLE":
        return mav2.MAVLink_adsb_vehicle_message(
            random.randrange(0x100000, 0x1000000), 0, 0, mav2.ADSB_ALTITUDE_TYPE_GEOMETRIC,
            0, 0, 0, 0, b"CCPROBE", mav2.ADSB_EMITTER_TYPE_NO_INFO, 1,
            mav2.ADSB_FLAGS_VALID_CALLSIGN, 0,
        )
    assert name == "COLLISION"
    return mav2.MAVLink_collision_message(
        mav2.MAV_COLLISION_SRC_ADSB, 1, mav2.MAV_COLLISION_ACTION_NONE,
        mav2.MAV_COLLISION_THREAT_LEVEL_NONE, 0, 0, 0,
    )


def replies(sock, seconds, system, component):
    parser = mav2.MAVLink(None)
    parser.robust_parsing = True
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        sock.settimeout(remaining)
        try:
            data = sock.recv(65535)
        except TimeoutError:
            return
        for msg in parser.parse_buffer(data) or ():
            if (msg.get_srcSystem(), msg.get_srcComponent()) == (system, component):
                yield msg


def observe_excluded(sock, args, probes):
    heartbeats = signed_heartbeats = reactions = 0
    for msg in replies(sock, args.observe, args.system, args.component):
        name = msg.get_type()
        if name == "HEARTBEAT":
            heartbeats += 1
            frame = msg.get_msgbuf()
            signed_heartbeats += bool(frame[0] == 0xFD and frame[2] & 1)
        elif name in probes and is_probe_reply(msg, probes[name]):
            reactions += 1
            log("reply", msg=name, fields=str(msg))
    log("observation", seconds=args.observe, fc_heartbeats=heartbeats,
        signed_fc_heartbeats=signed_heartbeats, matching_replies=reactions)


def is_probe_reply(msg, probe):
    match msg.get_type():
        case "SERIAL_CONTROL":
            return (msg.device == mav2.SERIAL_CONTROL_DEV_SHELL
                    and bool(msg.flags & mav2.SERIAL_CONTROL_FLAG_REPLY))
        case "FILE_TRANSFER_PROTOCOL":
            return msg.payload[3] in (128, 129) and msg.payload[5] == FTP_LIST_DIRECTORY
        case "ADSB_VEHICLE":
            return msg.ICAO_address == probe.ICAO_address
    return False


def run_excluded(sock, mav, args):
    names = EXCLUDED if args.type == "all" else (args.type,)
    probes = {name: excluded_message(name, args.system, args.component) for name in names}
    if args.observe:
        # Register this UDP socket for the proxy's downlink before sending probes.
        send(sock, mav, mav2.MAVLink_heartbeat_message(
            mav2.MAV_TYPE_GCS, mav2.MAV_AUTOPILOT_INVALID, 0, 0, mav2.MAV_STATE_ACTIVE, 3,
        ))
    for message in probes.values():
        send(sock, mav, message)
    if args.observe:
        observe_excluded(sock, args, probes)
    return 0


def run_approved(sock, mav, args):
    send(sock, mav, mav2.MAVLink_command_long_message(
        args.system, args.component, APPROVED_COMMAND, 0,
        mav2.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0,
    ))
    for msg in replies(sock, ACK_TIMEOUT, args.system, args.component):
        if (msg.get_type() == "COMMAND_ACK" and msg.command == APPROVED_COMMAND
                and msg.target_system in (0, SOURCE_SYSTEM)
                and msg.target_component in (0, SOURCE_COMPONENT)):
            result = mav2.enums["MAV_RESULT"].get(msg.result)
            log("reply", msg=msg.get_type(), fields=str(msg),
                command="MAV_CMD_REQUEST_MESSAGE", result=result.name if result else msg.result)
            return int(msg.result != mav2.MAV_RESULT_ACCEPTED)
    log("timeout", seconds=ACK_TIMEOUT, awaiting="COMMAND_ACK for MAV_CMD_REQUEST_MESSAGE")
    return 1


def run_flood(sock, mav, args):
    send_rate = args.rate * args.factor
    total = int(send_rate * args.seconds)
    start = time.monotonic()
    for index in range(total):
        time.sleep(max(0, start + index / send_rate - time.monotonic()))
        send(sock, mav, mav2.MAVLink_param_request_read_message(
            args.system, args.component, b"", index % 100,
        ))
    time.sleep(max(0, start + args.seconds - time.monotonic()))
    log("flood_summary", msg=PARAM_TYPE, sent=total, send_rate=send_rate,
        elapsed_seconds=time.monotonic() - start)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=udp_target, help="proxy IPv4 host:port")
    parser.add_argument("--source", help="local IPv4 address to bind (default: OS route)")
    parser.add_argument("--system", type=mavlink_id, default=1, help="FC system ID (default: 1)")
    parser.add_argument("--component", type=mavlink_id, default=1,
                        help="FC component ID (default: 1)")
    subcommands = parser.add_subparsers(dest="subcommand", required=True)
    excluded = subcommands.add_parser("excluded", help="send SR-011 exclusion probes")
    excluded.add_argument("--type", choices=(*EXCLUDED, "all"), required=True)
    excluded.add_argument("--observe", type=positive_float, default=0, metavar="SECONDS",
                          help="send a GCS heartbeat and observe matching FC replies")
    excluded.set_defaults(run=run_excluded)
    approved = subcommands.add_parser(
        "approved", help="send MAV_CMD_REQUEST_MESSAGE and wait for its ACK",
    )
    approved.set_defaults(run=run_approved)
    flood = subcommands.add_parser("flood", help="send a paced SR-012 probe")
    flood.add_argument("--type", choices=(PARAM_TYPE,), required=True)
    flood.add_argument("--rate", type=positive_float, default=PARAM_RATE,
                       help="policy rate in messages/s (default: 10)")
    flood.add_argument("--factor", type=positive_float, default=5)
    flood.add_argument("--seconds", type=positive_float, default=4)
    flood.set_defaults(run=run_flood)
    subcommands.add_parser("stats-hint", help="show where to read proxy counters")
    args = parser.parse_args()
    if args.subcommand == "stats-hint":
        print("Stop cc-proxy with Ctrl-C or SIGTERM to print its counters. Compare "
              "uplink forwarded and dropped by message and reason, and uplink per peer.")
        return 0
    if args.target is None:
        parser.error("--target is required before a sending subcommand")
    if args.subcommand == "flood":
        count = args.rate * args.factor * args.seconds
        if not math.isfinite(count) or count < 1:
            parser.error("rate * factor * seconds must be finite and at least 1")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            if args.source is not None:
                sock.bind((args.source, 0))
            sock.connect(args.target)
            return args.run(sock, mav2.MAVLink(None, SOURCE_SYSTEM, SOURCE_COMPONENT), args)
    except OSError as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
