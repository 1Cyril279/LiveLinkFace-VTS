"""Bounded, local-only LLF v1 stream. No identity fields enter the writer queue."""

import json
import os
import queue
import stat
import threading
import time
import uuid
from pathlib import Path

from profiles import unique
from protocol import BLENDSHAPES

LIMIT = 256 * 1024**2
MAX_T = 1800_000_000
MAX_N = 250000
ORIENTATIONS = ("portrait", "landscape_left", "landscape_right", "upside_down")


def header(o):
    return dict(type="header", format="LLF", version=1, layout="arkit-v6-61", unit="us", orientation=o)


def end(n, t, d, s, recovered=False):
    return dict(type="end", frames=n, durationUs=t, dropped=d, segments=s + 1, recovered=recovered)


def encode(d):
    return (json.dumps(d, separators=(",", ":"), allow_nan=False) + "\n").encode()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def ints(d, *keys):
    return all(type(d[k]) == int and 0 <= d[k] < 2**63 for k in keys)


def identity(path):
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_size <= LIMIT, "需要不超过 256 MiB 的普通文件")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


class Clip:
    def __init__(self, path, partial=False, cancel=None):
        self.path = Path(path)
        self.identity = identity(self.path)
        self.index = []
        self.info = None
        self.error = ""
        self.offset = 0
        number = n = 0
        seq = t = seg = -1
        with self.path.open("rb") as f:
            try:
                while True:
                    if cancel and cancel.is_set():
                        raise InterruptedError("已取消")
                    pos = f.tell()
                    line = f.readline(16385)
                    number += 1
                    check(line and len(line) <= 16384, "缺少结束行或行过长")
                    row = json.loads(line.decode("utf8"), object_pairs_hook=unique)
                    check(type(row) == dict, "需要 JSON 对象")
                    if number == 1:
                        o = row.get("orientation")
                        check(
                            o in ORIENTATIONS and row == header(o) and type(row["version"]) == int,
                            "未知文件头、版本或方向",
                        )
                        self.orientation = o
                    elif row.get("type") == "end":
                        check(
                            n > 0
                            and row.keys() == end(0, 0, 0, 0).keys()
                            and ints(row, "frames", "durationUs", "dropped", "segments")
                            and type(row["recovered"]) == bool,
                            "结束行格式错误",
                        )
                        check(
                            row == end(n, t, row["dropped"], seg, row["recovered"])
                            and row["dropped"] >= seq + 1 - n,
                            "结束统计不符",
                        )
                        check(not f.read(1), "结束行后存在数据")
                        self.info = row
                        break
                    else:
                        check(
                            row.keys() == {"type", "seq", "t", "segment", "v"}
                            and row["type"] == "frame"
                            and ints(row, "t", "seq", "segment"),
                            "帧格式错误",
                        )
                        i, u, s, v = (row[k] for k in ("seq", "t", "segment", "v"))
                        check(
                            n < MAX_N
                            and u <= MAX_T
                            and (
                                (n == 0 and i == u == s == 0)
                                or (n > 0 and i > seq and u > t and s - seg in (0, 1))
                            ),
                            "序号、时间、段号或长度错误",
                        )
                        check(
                            type(v) == list
                            and len(v) == 61
                            and all(type(x) in (int, float) and abs(x) <= 3.4028234663852886e38 for x in v),
                            "需要 61 个有限 float32 范围的数值",
                        )
                        if u // 1000000 != t // 1000000 or s != seg:
                            self.index.append((u, pos, n, s))
                        n += 1
                        seq, t, seg = i, u, s
                    self.offset = f.tell()
            except (ValueError, RecursionError, OverflowError, TypeError) as exc:
                self.error = f"第 {number} 行 · {exc}"
                if not partial or not n:
                    raise ValueError(self.error) from exc
                self.info = end(n, t, seq + 1 - n, seg, True)
        self.verify()

    def verify(self):
        check(identity(self.path) == self.identity, "文件已更改，请重新打开")

    def rows(self, start_us=0):
        self.verify()
        with self.path.open("rb") as f:
            start = 0
            if start_us > 0:
                segment = -1
                offset = self.index[0][1]
                for t, pos, n, s in self.index:
                    if t > start_us:
                        break
                    if not n or s != segment:
                        offset, start = pos, n
                    segment = s
                f.seek(offset)
            else:
                f.readline(16385)
            for i in range(start, self.info["frames"]):
                self.verify()
                row = json.loads(f.readline(16385))
                self.verify()
                yield row
        self.verify()

    def recover(self, directory):
        dest = new_path(directory)
        with dest.open("xb") as f:
            f.write(encode(header(self.orientation)))
            for r in self.rows():
                f.write(encode(r))
            f.write(encode(self.info | {"recovered": True}))
            f.flush()
            os.fsync(f.fileno())
        return publish(dest)


def new_path(directory):
    directory.mkdir(exist_ok=True, parents=True)
    return directory / (uuid.uuid4().hex + ".llf.jsonl.part")


def publish(part):
    Clip(part)
    dest = part.with_suffix("")
    if os.name == "nt":
        part.rename(dest)
    else:
        os.link(part, dest)
        part.unlink()
    return dest


class Recorder:
    def __init__(self, directory, orientation):
        self.directory = directory
        self.orientation = orientation
        self.q = queue.Queue(512)
        self.stop = threading.Event()
        self.paused = self.origin = None
        self.skip = self.segment = self.seq = self.dropped = self.frames = self.size = self.high = 0
        self.t = -1
        self.split = False
        self.error = ""
        self.path = None
        self.thread = threading.Thread(target=self.write, daemon=True)
        self.thread.start()

    def pause(self, ns):
        if self.paused is not None:
            self.skip += ns - self.paused
            self.paused = None
            self.split = True
        else:
            self.paused = ns

    def push(self, ns, values):
        if self.stop.is_set() or self.paused is not None:
            return
        if self.origin is None:
            self.origin = ns
        u = max(self.t + 1, (ns - self.origin - self.skip) // 1000)
        if u > MAX_T:
            self.stop.set()
            return
        s = self.segment + int(self.t >= 0 and (self.split or u - self.t > 1000000))
        try:
            self.q.put_nowait(
                dict(type="frame", seq=self.seq, t=u, segment=s, v=[values[k] for k in BLENDSHAPES])
            )
            self.segment, self.t, self.split = s, u, False
            self.high = max(self.high, self.q.qsize())
        except queue.Full:
            self.dropped += 1
        self.seq += 1
        if self.seq - self.dropped >= MAX_N or u >= MAX_T:
            self.stop.set()

    def write(self):
        try:
            part = new_path(self.directory)
            last = time.monotonic()
            with part.open("xb") as f:
                f.write(encode(header(self.orientation)))
                while not self.stop.is_set() or not self.q.empty():
                    if time.monotonic() - last >= 1:
                        f.flush()
                        last = time.monotonic()
                    try:
                        row = self.q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    line = encode(row)
                    if f.tell() + len(line) + 256 > LIMIT:
                        self.stop.set()
                        break
                    f.write(line)
                    self.size = f.tell()
                    self.frames += 1
                    t, s = row["t"], row["segment"]
                if self.frames:
                    f.write(encode(end(self.frames, t, self.seq - self.frames, s)))
                f.flush()
                os.fsync(f.fileno())
            if not self.frames:
                part.unlink()
                self.error = "没有可保存的帧"
            else:
                self.path = publish(part)
        except Exception as exc:
            self.error = f"录制失败，检查临时文件 · {exc}"
        finally:
            self.stop.set()
