import csv
import os
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from mapping import Mapper
from protocol import BLENDSHAPES, CHANNELS, EXPRESSIONS, FaceFrame
from recording import check
from rules import Engine

COLUMNS = (
    "FaceAngleX FaceAngleY FaceAngleZ MouthOpen MouthSmile MouthX Brows BrowLeftY BrowRightY EyeOpenLeft EyeOpenRight EyeSmileLeft EyeSmileRight EyeLeftX EyeLeftY EyeRightX EyeRightY CheekPuff TongueOut LLFBodyX LLFBodyY LLFBodyZ LLFBreath".split()
    + ["LLF" + k for k in CHANNELS + EXPRESSIONS]
)


def compare(clip, settings, start_us=0):
    last = None
    for row in clip.rows(start_us):
        seg = row["segment"]
        now = row["t"] / 1e6
        frame = FaceFrame("", "", dict(zip(BLENDSHAPES, row["v"])), "replay", row["seq"])
        if last != seg:
            mappers = [Mapper() for s in settings]
            engines = [Engine() for s in settings]
            last = seg
        outputs = []
        hits = []
        for m, e, s in zip(mappers, engines, settings):
            outputs.append(m.map(frame, s, now))
            hits.append([r["ruleID"] for r in e.update(s.rules, m.features, now)])
        yield row, outputs, hits


def export(clip, path, settings=None, columns=(), cancel=None, progress=None):
    path = Path(path)
    check(path.suffix.lower() == ".csv" and not path.exists(), "请选择新的 CSV 文件名")
    if settings:
        check(
            len(settings) == 2
            and columns
            and set(columns) <= set(COLUMNS)
            and len(set(columns)) == len(columns),
            "对比列无效",
        )
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf8", newline="", dir=path.parent, delete=False
    ) as f:
        tmp = Path(f.name)
    try:
        with tmp.open("w", encoding="utf8", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                ["seq", "t_us", "segment"]
                + ([p + k for k in columns for p in ("A_", "B_", "delta_")] if settings else BLENDSHAPES)
            )
            seq = compare(clip, settings) if settings else ((row, None, None) for row in clip.rows())
            for n, (row, outputs, _) in enumerate(seq, 1):
                if cancel and cancel.is_set():
                    raise InterruptedError("已取消")
                data = row["v"]
                if settings:
                    a, b = outputs
                    data = []
                    for k in columns:
                        data.extend([a.get(k), b.get(k), b[k] - a[k] if k in a and k in b else None])
                w.writerow([row["seq"], row["t"], row["segment"]] + [0 if x == 0 else x for x in data])
                if progress and n % 100 == 0:
                    progress(n / clip.info["frames"])
        clip.verify()
        if os.name == "nt":
            tmp.rename(path)
        else:
            os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def metrics(clip, settings, key, start, end, step=None, cancel=None):
    # Step annotation: jump time, return time (us), baseline and plateau.
    results = [dict(n=0, mean=0, m2=0, t90=None, overshoot=None, back=None) for _ in settings]
    moving = False
    for row, vals, _ in compare(clip, settings):
        if cancel and cancel.is_set():
            raise InterruptedError("已取消")
        t = row["t"]
        if t >= end:
            break
        if t < start:
            continue
        moving |= any(abs(x) > 1e-5 for x in row["v"][52:55])
        for r, v in zip(results, vals):
            if key not in v:
                continue
            x = v[key]
            if not step or t < step[0]:
                r["n"] += 1
                diff = x - r["mean"]
                r["mean"] += diff / r["n"]
                r["m2"] += diff * (x - r["mean"])
            else:
                rise, fall, low, high = step
                y = (x - low) / (high - low)
                if t < fall:
                    if y >= 0.9 and r["t90"] is None:
                        r["t90"] = (t - rise) / 1000
                    r["overshoot"] = max(r["overshoot"] or 0, (y - 1) * abs(high - low))
                elif abs(y) <= 0.1 and r["back"] is None:
                    r["back"] = (t - fall) / 1000
    check(moving or not key.startswith(("FaceAngle", "LLFBody")), "旋转全零，无法计算")
    for r in results:
        r["sigma"] = (r["m2"] / r["n"]) ** 0.5 if r["n"] > 1 else None
    return results


class Clock:
    def __init__(self):
        self.t = self.ns = 0
        self.speed = 1

    def media(self, ns):
        return self.t + round((ns - self.ns) * self.speed / 1000)

    def anchor(self, t, ns):
        self.t, self.ns = t, ns

    def rate(self, speed, ns):
        check(speed in (0.25, 0.5, 1, 1.5, 2), "倍速无效")
        self.anchor(self.media(ns), ns)
        self.speed = speed


class Player:
    """Only the decoder touches iterators. Seek generation invalidates all pending results."""

    def __init__(self, clip, settings):
        self.clip = clip
        self.settings = settings
        self.clock = Clock()
        self.generation = 0
        self.lock = threading.RLock()
        self.closed = self.playing = self.send = False
        self.busy = True
        self.side = 0
        self.t = 0
        self.loop = None
        self.error = ""
        self.current = None
        self.history = deque(maxlen=1200)
        self.events = deque(maxlen=20)
        self.command = (0, False, False)
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.worker.start()

    def pause(self):
        with self.lock:
            self.send = self.playing = False
            self.generation += 1
            self.busy = False
            self.command = None
            self.rebuild = True

    def seek(self, t=0, step=False, resume=False):
        with self.lock:
            self.pause()
            self.busy = True
            self.command = (max(0, min(t, self.clip.info["durationUs"])), step, resume)

    def play(self):
        with self.lock:
            check(self.clip.info["frames"] > 1 and not self.busy and not self.error, "片段未就绪或只有一帧")
            if (
                getattr(self, "rebuild", False)
                and self.t < self.clip.info["durationUs"]
                and (not self.loop or self.loop[0] <= self.t < self.loop[1])
            ):
                self.seek(self.t, resume=True)
            elif (
                self.current is None
                or self.t >= self.clip.info["durationUs"]
                or self.loop
                and not self.loop[0] <= self.t < self.loop[1]
            ):
                self.seek(self.loop[0] if self.loop else 0, resume=True)
            else:
                self.clock.anchor(self.t, time.monotonic_ns())
                self.playing = True

    def output(self):
        with self.lock:
            if (
                not self.send
                or not self.playing
                or self.busy
                or not self.current
                or self.clock.media(time.monotonic_ns()) - self.t > 250000
            ):
                return {}
            if self.t - self.current[0]["t"] > 1000000 and self.settings[self.side].tracking_lost == "idle":
                return {}
            return self.current[1][self.side]

    def run(self):
        try:
            stream = None
            pending = None
            while not self.closed:
                with self.lock:
                    command, self.command = self.command, None
                    gen = self.generation
                    playing = self.playing
                    loop = self.loop
                    goal = self.clock.media(time.monotonic_ns()) if playing else self.t
                    self.t = min(goal, self.clip.info["durationUs"])
                if not command and not playing:
                    time.sleep(0.01)
                    continue
                self.clip.verify()
                if command:
                    goal, step, resume = command
                    stream = compare(self.clip, self.settings, goal)
                    pending = next(stream)
                    local = deque(maxlen=1200)
                    events = deque(maxlen=20)
                elif loop and goal >= loop[1]:
                    with self.lock:
                        if self.generation == gen:
                            self.seek(loop[0], resume=True)
                    continue
                else:
                    step = resume = False
                    local, events = self.history, self.events
                sample = None
                while pending and (pending[0]["t"] <= goal or step):
                    if self.generation != gen or self.closed:
                        break
                    sample = pending
                    row, out, hits = sample
                    local.append((row["t"], out))
                    while local[0][0] < row["t"] - 5000000:
                        local.popleft()
                    if any(hits):
                        events.append((row["t"], hits))
                    pending = next(stream, None)
                    if step and row["t"] > goal:
                        break
                    if not command and goal - row["t"] > 250000:
                        self.busy = True
                with self.lock:
                    if self.generation != gen:
                        stream = pending = None
                        continue
                    if sample:
                        self.current = sample
                    if command:
                        self.rebuild = False
                        self.t = sample[0]["t"] if step else goal
                        self.history, self.events = local, events
                        if resume:
                            self.clock.anchor(goal, time.monotonic_ns())
                            self.playing = True
                    self.busy = False
                    if pending is None and not loop:
                        self.playing = self.send = False
                time.sleep(0.003)
        except Exception as exc:
            self.error = str(exc)
            self.pause()
