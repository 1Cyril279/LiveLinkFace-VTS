"""Rule evaluation uses only distinct media timestamps. No transport access."""

import re

from curves import check
from expressions import FEATURES

TEMPLATES = {
    "tongue": ("mouth", 150, dict(TongueOut=0.6, mouth=0.12)),
    "angry": ("emotion", 250, dict(meanBrowDown=0.45, maxNoseSneer=0.25, meanMouthFrown=0.20)),
    "sad": ("emotion", 250, dict(BrowInnerUp=0.45, meanMouthFrown=0.30)),
    "surprise": ("emotion", 180, dict(meanEyeWide=0.30, BrowInnerUp=0.35, mouth=0.45)),
    "smirk": ("emotion", 200, dict(maxMouthSmile=0.45, diffMouthSmile=0.28)),
    "happyEyes": ("emotion", 200, dict(meanMouthSmile=0.50, meanCheekSquint=0.30)),
    "pucker": ("mouth", 180, dict(MouthPucker=0.55, mouth=-0.35)),
    "puff": ("mouth", 180, dict(CheekPuff=0.70, mouth=-0.20)),
    "browRaise": ("brow", 200, dict(diffBrowOuterUp=0.30, maxBrowOuterUp=0.45)),
    "wink": ("eye", 500, dict(openEyeLeft=-0.15, openEyeRight=0.65, absYawDeg=-15)),
    "doubleBlink": ("eye", 0, {}),
}
TYPES = ("TriggerAnimation", "ToggleExpression")


def template(name):
    group, hold, values = TEMPLATES[name]
    conditions = [
        dict(
            feature=k,
            op="gte" if x > 0 else "lte",
            enter=abs(x),
            exit=20 if k == "absYawDeg" else round(abs(x - 0.1), 4),
        )
        for k, x in values.items()
    ]
    return dict(
        ruleID=name,
        group=group,
        priority=10,
        enabled=True,
        kind="all" if values else name,
        conditions=conditions,
        holdMs=hold,
        releaseMs=100,
        cooldownMs=1500,
        action=dict(kind="preview"),
    )


def require(ok):
    if not ok:
        raise ValueError("规则字段、目标或阈值无效")


def validate(items):
    require(type(items) == list and len(items) <= 32)
    ids = set()
    for r in items:
        require(type(r) == dict and r.keys() == template("tongue").keys())
        for k in ("ruleID", "group"):
            require(isinstance(r[k], str) and re.fullmatch("[A-Za-z0-9_-]{1,32}", r[k]))
        require(r["ruleID"] not in ids and type(r["enabled"]) == bool)
        ids.add(r["ruleID"])
        for k, limit in (("priority", 100), ("holdMs", 5000), ("releaseMs", 2000), ("cooldownMs", 60000)):
            check(r[k], 0, limit, int)
        cs = r["conditions"]
        require(
            type(cs) == list
            and (
                r["kind"] == "all"
                and 1 <= len(cs) <= 8
                or r["kind"] == "doubleBlink"
                and not cs
                and not r["holdMs"]
            )
        )
        for c in cs:
            require(
                type(c) == dict
                and c.keys() == {"feature", "op", "enter", "exit"}
                and c["feature"] in FEATURES
            )
            for k in ("enter", "exit"):
                check(c[k], 0, 180 if c["feature"] == "absYawDeg" else 1)
            require(
                c["op"] == "gte" and c["enter"] > c["exit"] or c["op"] == "lte" and c["enter"] < c["exit"]
            )
        a = r["action"]
        require(type(a) == dict)
        if a == {"kind": "preview"}:
            continue
        require(isinstance(a.get("hotkeyID"), str) and re.fullmatch("[a-fA-F0-9]{32}", a["hotkeyID"]))
        if a.get("kind") == "hotkey":
            require(a.keys() == {"kind", "hotkeyID", "type"} and a["type"] in TYPES)
        else:
            require(
                a.get("kind") == "expression"
                and a.keys() == {"kind", "hotkeyID", "expressionFile", "fadeTime"}
            )
            check(a["fadeTime"], 0, 2)
            require(
                isinstance(a["expressionFile"], str)
                and re.fullmatch(r"[^/\\:\x00-\x1f]{1,200}\.exp3\.json", a["expressionFile"])
            )


class Blink:
    start = first = None

    def sample(self, t, f):
        l, r = f.get("openEyeLeft"), f.get("openEyeRight")
        if l is None or r is None or min(l, r) <= 0.2 and max(l, r) >= 0.7:
            self.first = self.start = None
        elif self.start is None:
            if max(l, r) <= 0.2:
                self.start = t
        elif t - self.start > 300:
            self.start = self.first = None
            self.block = True
        elif min(l, r) >= 0.7:
            d = t - self.start
            self.start = None
            if d < 40 or getattr(self, "block", False):
                self.first = None
            elif self.first is not None and 120 <= t - self.first <= 550:
                self.first = None
                return True
            else:
                self.first = t
        if l is not None and r is not None and min(l, r) >= 0.7:
            self.block = False
        return False


class Engine:
    def __init__(self):
        self.last = None
        self.states = {}
        self.active = {}
        self.status = {}
        self.blink = Blink()

    def update(self, items, f, now):
        t = round(now * 1000, 5)
        if self.last is not None:
            if t <= self.last:
                return []
            if t - self.last > 150:
                self.__init__()
        self.last = t
        pulse = self.blink.sample(t, f)
        hits = []
        busy = {r["group"] for r in self.active.values()}
        for r in sorted(items, key=lambda r: (-r["priority"], r["ruleID"])):
            if not r["enabled"]:
                continue
            key = r["ruleID"]
            s = self.states.setdefault(key, {"mode": "neutral", "until": -1})
            cs = r["conditions"]
            valid = all(c["feature"] in f for c in cs) if cs else "openEyeLeft" in f and "openEyeRight" in f
            enter = valid and (
                all(
                    f[c["feature"]] >= c["enter"] if c["op"] == "gte" else f[c["feature"]] <= c["enter"]
                    for c in cs
                )
                if cs
                else pulse
            )
            leave = (
                not valid
                or not cs
                or any(
                    f[c["feature"]] <= c["exit"] if c["op"] == "gte" else f[c["feature"]] >= c["exit"]
                    for c in cs
                )
            )
            mode = s["mode"]
            if mode == "neutral":
                if enter or not valid or not cs and min(f["openEyeLeft"], f["openEyeRight"]) < 0.7:
                    s.pop("from", None)
                elif t - s.setdefault("from", t) >= 100:
                    s["mode"] = "ready"
                    s.pop("from")
            elif mode in ("hit", "blocked"):
                if not leave:
                    s.pop("end", None)
                elif t - s.setdefault("end", t) >= (r["releaseMs"] if cs else 0):
                    if mode == "hit":
                        self.active.pop(key, None)
                        s["until"] = t + r["cooldownMs"]
                    s["mode"] = "ready"
                    s.pop("end")
            elif not enter:
                s.pop("from", None)
            elif t < s["until"] or t - s.setdefault("from", t) >= r["holdMs"]:
                s.pop("from", None)
                if t < s["until"] or r["group"] in busy:
                    s["mode"] = "blocked"
                else:
                    s["mode"] = "hit"
                    self.active[key] = r
                    busy.add(r["group"])
                    hits.append(r)
            self.status[key] = dict(neutral="等待中性", hit="命中", blocked="互斥或冷却", ready="待命")[
                s["mode"]
            ] + (f" {t - s['from']:.0f}ms" if "from" in s else "")
        return hits
