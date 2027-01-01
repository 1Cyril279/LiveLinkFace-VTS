"""Versioned local profiles. Tk owns profile edits; workers receive settings snapshots."""

import json
import math
import re
from copy import deepcopy
from dataclasses import asdict, replace
from statistics import median

from curves import defaults, merge
from mapping import Settings, clamp, eye_direction

PERSON = ("head_zero", "gaze_zero", "blink_zero", "neutral", "peak")
GLOBAL = ("udp_port", "vts_port", "fps", "source_ip", "phone_orientation")
LEGACY = {"head_gain", "blink_gain", "eye_open_gain"}
COMMON = set(
    "smoothing_ms blink_smoothing_ms mouth_gain eye_gain smile_gain brow_gain blink_sync tracking_lost invert_x invert_y invert_z swap_eyes invert_gaze mode channels filter smoothing tongue_gain cheek_gain min_cutoff beta d_cutoff gaze_beta notes".split()
)
MODEL = COMMON | set("axes eyes stability recoveryMs mouthGate mouthEnhanced microGain rules body".split())


def model_data(s):
    return subset(s, MODEL) | defaults(s)


def scrub(profile):
    for r in profile.get("rules", []):
        r["action"] = {"kind": "preview"}
    profile["notes"] = {
        k: v
        for k, v in profile.get("notes", {}).items()
        if not any(x in str(k) + v for x in ("/", "\\", ":"))
    }
    return profile


STEPS = {
    "自然表情": (
        "JawOpen",
        "TongueOut",
        "CheekPuff",
        "MouthSmileLeft",
        "MouthSmileRight",
        "EyeWideLeft",
        "EyeWideRight",
    ),
    "闭眼": ("EyeBlinkLeft", "EyeBlinkRight"),
    "睁大眼": ("EyeWideLeft", "EyeWideRight"),
    "张嘴": ("JawOpen",),
    "微笑": ("MouthSmileLeft", "MouthSmileRight"),
    "鼓腮": ("CheekPuff",),
    "吐舌": ("TongueOut",),
}


def calibrate_step(settings, step, frames):
    if len(frames) < 30:
        raise ValueError("有效采样不足 30 帧，请保持 LIVE 开启并重试")

    def series(key):
        return [f.values[key] for f in frames]

    neutral, peak = dict(settings.neutral), dict(settings.peak)
    if step == "自然表情":
        angles = []
        for key in ("HeadYaw", "HeadPitch", "HeadRoll"):
            values = series(key)
            values = [values[0] + math.remainder(x - values[0], math.tau) for x in values]
            center = median(values)
            if median(abs(x - center) for x in values) > 0.06:
                raise ValueError("头部移动过大，请保持静止")
            angles.append(center)
        eyes = tuple(median(series("EyeBlink" + side)) for side in ("Left", "Right"))
        if max(eyes) >= 0.9:
            raise ValueError("请自然睁眼")
        gaze = tuple(
            median(eye_direction(f.values, s)[axis] for f in frames)
            for s in ("Left", "Right")
            for axis in (0, 1)
        )
        for key in STEPS[step]:
            neutral[key] = clamp(median(series(key)))
        neutral.update(zip(STEPS["闭眼"], eyes))
        peak = {k: v for k, v in peak.items() if v - neutral.get(k, 0) >= 0.1}
        return replace(
            settings, head_zero=tuple(angles), blink_zero=eyes, gaze_zero=gaze, neutral=neutral, peak=peak
        )
    for key in STEPS[step]:
        values = sorted(series(key))
        high = clamp(values[math.ceil(0.95 * len(values)) - 1])
        if high - neutral.get(key, 0) < 0.1:
            raise ValueError(f"{key} 动作幅度不足，重试或跳过")
        peak[key] = high
    return replace(settings, peak=peak)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("档案含重复字段")
    return obj


def subset(settings, keys):
    values = asdict(settings)
    return {k: values[k] for k in sorted(keys)}


def normalize(patch):
    for old, new in (("smoothingMs", "smoothing"), ("bindingNotes", "notes")):
        if old in patch:
            if new in patch:
                raise ValueError("重复字段")
            patch[new] = patch.pop(old)
    for key, value in patch.pop("gain", {}).items():
        name = key + "_gain"
        if name in patch:
            raise ValueError("重复增益")
        patch[name] = value


def validate_patch(data, keys):
    if not isinstance(data, dict) or set(data) - set(keys):
        raise ValueError("档案存在未知字段")
    for key in ("head_zero", "gaze_zero", "blink_zero"):
        if key in data and (
            not isinstance(data[key], (list, tuple)) or any(type(n) not in (int, float) for n in data[key])
        ):
            raise ValueError("校准格式错误")
    replace(Settings(), **data).validate()


class Profiles:
    def __init__(self, storage, base):
        self.path = storage.directory / "profiles.v2.json"
        old = storage.directory / "profiles.v1.json"
        self.blocked = ""
        self.model = ""
        self.data = {
            "schemaVersion": 2,
            "activePerson": "默认",
            "global": subset(base, GLOBAL),
            "people": {"默认": {base.phone_orientation: subset(base, PERSON)}},
            "defaultProfile": scrub(model_data(base)),
            "models": {},
        }
        if self.path.exists() or old.exists():
            try:
                self.data = self.read(self.path if self.path.exists() else old)
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as exc:
                self.blocked = f"档案无效，已保护原文件。{exc}"

    @staticmethod
    def read(path):
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("档案超过 16 MiB")
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        if (
            not isinstance(data, dict)
            or type(data.get("schemaVersion")) != int
            or data["schemaVersion"] not in (1, 2)
        ):
            raise ValueError("未知档案版本")
        if set(data) - {"schemaVersion", "people", "activePerson", "global", "defaultProfile", "models"}:
            raise ValueError("存在未知字段")
        validate_patch(data.get("global", {}), GLOBAL)
        legacy = data["schemaVersion"] == 1
        base = data["defaultProfile"]
        if legacy:
            normalize(base)
        keys = COMMON | LEGACY if legacy else MODEL
        validate_patch(base, keys)
        if any(r["action"]["kind"] != "preview" for r in base.get("rules", [])):
            raise ValueError("默认档案只允许预演")
        models = {}
        if not isinstance(data["models"], dict):
            raise TypeError("模型档案无效")
        for model, patch in data["models"].items():
            if not re.fullmatch("[0-9a-fA-F]{32}", model):
                raise ValueError("模型 ID 无效")
            if legacy:
                normalize(patch)
            combined = merge(base, patch)
            validate_patch(combined, keys)
            if model.lower() in models:
                raise ValueError("重复模型 ID")
            models[model.lower()] = model_data(Settings(**combined)) if legacy else patch
        data["models"] = models
        if legacy:
            data["schemaVersion"] = 2
            data["defaultProfile"] = model_data(Settings(**base))
        if not isinstance(data["people"], dict) or data["activePerson"] not in data["people"]:
            raise ValueError("个人档案不存在")
        for name, items in data["people"].items():
            if not name.strip() or len(name) > 64 or not isinstance(items, dict):
                raise ValueError("个人档案格式无效")
            if set(items) & set(PERSON):
                items = data["people"][name] = {"portrait": items}
            for orientation, patch in items.items():
                Settings(phone_orientation=orientation).validate()
                validate_patch(patch, PERSON)
        return data

    def settings(self, demo=False, orientation=None):
        d = self.data
        base = replace(Settings(), **d.get("global", {}))
        if orientation:
            base = replace(base, phone_orientation=orientation)
        personal = d["people"][d["activePerson"]].get(base.phone_orientation, {})
        profile = d["defaultProfile"]
        model = self.model.lower()
        if model and model not in d["models"]:
            profile = profile | {"mode": "compat", "channels": (), "notes": {}, "rules": [], "body": {}}
        s = replace(base, **personal, **deepcopy(merge(profile, d["models"].get(model, {}))), demo=demo)
        cfg = defaults(s)
        return replace(
            s,
            **cfg,
            head_gain=cfg["axes"]["X"]["gain"],
            blink_gain=cfg["eyes"]["left"]["blinkGain"],
            eye_open_gain=cfg["eyes"]["left"]["openGain"],
        )

    def capture(self, s):
        s.validate()
        d = self.data
        d["global"] = subset(s, GLOBAL)
        d["people"][d["activePerson"]][s.phone_orientation] = subset(s, PERSON)
        if self.model:
            d["models"][self.model.lower()] = model_data(s)
        else:
            d["defaultProfile"] = scrub(model_data(s))

    def save(self, path=None, personal=True):
        if path is None and self.blocked:
            raise ValueError(self.blocked)
        data = deepcopy(self.data)
        if path:
            for p in data["models"].values():
                scrub(p)
            scrub(data["defaultProfile"])
        if not personal:
            data = data | {
                "activePerson": "默认",
                "people": {"默认": {}},
                "global": dict(data.get("global", {}), source_ip=""),
            }
        dest = path or self.path
        if path and (
            path.suffix.lower() != ".json"
            or path.resolve().name.lower()
            in ("tokens.json", "settings.json", "profiles.v1.json", "profiles.before-0.8.0.json")
            or path.resolve() == self.path.resolve()
            or path.resolve().name.lower().startswith("profiles.before-")
        ):
            raise ValueError("请另选导出文件")
        import tempfile
        from pathlib import Path

        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
            tmp = Path(handle.name)
        try:
            self.publish(tmp, dest, data, path)
        finally:
            tmp.unlink(missing_ok=True)

    def publish(self, tmp, dest, data, path):
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        self.read(tmp)
        if dest.exists() and not path:
            self.read(dest)
            before = dest.with_name("profiles.before-0.8.0.json")
            if not before.exists():
                before.write_bytes(dest.read_bytes())
            backup = dest.with_suffix(".bak.tmp")
            backup.write_bytes(dest.read_bytes())
            backup.replace(dest.with_suffix(".bak"))
        tmp.replace(dest)
