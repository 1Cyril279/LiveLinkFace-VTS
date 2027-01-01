import math
import socket
import statistics
import tempfile
import time
from pathlib import Path

from bridge import Bridge, Settings, Storage
from recording import Clip
from tests.test_bridge import MockVTS, packet, until


def main():
    with (
        MockVTS() as v,
        tempfile.TemporaryDirectory() as d,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s,
    ):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.bind(("127.0.0.1", 0))
            port = u.getsockname()[1]
        e = Bridge(Settings(vts_port=v.port, udp_port=port), Storage(Path(d)))
        e.start()
        until(lambda: e.state.connected)
        for record in (False, True):
            if record:
                e.record()
            t = time.monotonic()
            cpu = time.process_time()
            rx, tx = e.state.received, e.state.sent
            samples = []
            for i in range(3600):
                s.sendto(
                    packet(dict(HeadYaw=0.25 * math.sin(i / 30), JawOpen=0.3, TongueOut=0.4)),
                    ("127.0.0.1", port),
                )
                time.sleep(max(0, t + (i + 1) / 60 - time.monotonic()))
                if i % 300 == 299:
                    with e.stats.lock:
                        samples.extend(list(e.stats.samples))
                        e.stats.samples.clear()
            print(
                record,
                e.state.received - rx,
                e.state.sent - tx,
                round(time.process_time() - cpu, 3),
                len(samples),
                flush=True,
            )
            for k in (1, 2):
                values = [r[k] for r in samples if r[k] != None and r[0] >= t]
                print(k, statistics.median(values), statistics.quantiles(values, n=100)[94], flush=True)
        e.stop()
        until(lambda: not e.running and not e.recording, 10)
        print(e.recorder.high, e.recorder.dropped, Clip(e.recorder.path).info)


if __name__ == "__main__":
    main()
