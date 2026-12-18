import argparse
import logging
import time
import uuid
from pathlib import Path

import stapipy as st

from bridge_common import message
from discovery_state import valid_serial, write_state


LOGGER = logging.getLogger("rtsp_discovery")
SCAN_INTERVAL_SECONDS = 5


def discover():
    system = st.create_system()
    try:
        system.update_interface_list()
        serials = []
        for index in range(system.interface_count):
            interface = system.get_interface(index)
            interface.update_device_list()
            for device_index in range(interface.device_count):
                serial = interface.get_device_info(device_index).serial_number
                if not valid_serial(serial):
                    raise ValueError(message("discovery", "invalid_serial", serial=serial))
                serials.append(serial)
        if len(serials) != len(set(serials)):
            raise ValueError(message("discovery", "duplicate_serial"))
        return sorted(serials)
    finally:
        system.release()


def main():
    parser = argparse.ArgumentParser(description=message("discovery_cli", "description"))
    parser.add_argument("--state-file", type=Path, required=True, help=message("discovery_cli", "state"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    st.initialize()
    instance = uuid.uuid4().hex
    sequence = 0
    previous = None
    try:
        while True:
            started = time.monotonic()
            sequence += 1
            try:
                serials = discover()
                error = ""
                if serials != previous:
                    LOGGER.info(message("discovery", "visible", serials=serials))
                previous = serials
            except (st.PyStError, ValueError) as exc:
                LOGGER.exception(message("discovery", "scan_failed"))
                serials = []
                error = str(exc) or type(exc).__name__
                previous = None
            write_state(args.state_file, {
                "version": 1, "instance": instance, "sequence": sequence,
                "observed_at": time.time(), "ok": not error,
                "serials": serials, "error": error,
            })
            LOGGER.debug(message("discovery", "duration", seconds=time.monotonic() - started))
            time.sleep(SCAN_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        LOGGER.info(message("discovery", "shutdown"))


if __name__ == "__main__":
    main()
