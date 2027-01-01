import math


def channels(cfg):
    return ["LLFBody" + k for k, v in cfg.get("axes", {}).items() if v.get("enabled")] + (
        ["LLFBreath"] if cfg.get("breath", {}).get("enabled") else []
    )


class Body:
    def __init__(self):
        self.values = {}
        self.elapsed = 0

    def update(self, result, cfg, dt, missing=False):
        self.elapsed += dt or 0
        out = {}
        for k, a in cfg["axes"].items():
            if not a["enabled"]:
                continue
            key = "LLFBody" + k
            old = self.values.get(key, 0)
            target = 0 if missing else max(-10, min(10, result["FaceAngle" + k] * a["ratio"]))
            tau = cfg["followMs" if old * target >= 0 and abs(target) > abs(old) else "returnMs"]
            out[key] = target if not tau else old + (target - old) * (-math.expm1(-1000 * (dt or 0) / tau))
        breath = cfg["breath"]
        if breath["enabled"]:
            out["LLFBreath"] = (
                breath["amplitude"] * (1 - math.cos(math.tau * breath["bpm"] * self.elapsed / 60)) / 2
            )
        self.values = out
        result.update(out)
