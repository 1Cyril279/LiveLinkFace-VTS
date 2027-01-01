"""The bridge queues discrete edges. Only the VTS session thread performs I/O."""

import time

from rules import TYPES, Engine


def target(a):
    return a.get("expressionFile") or a.get("hotkeyID")


class Actions:
    def __init__(self):
        self.catalog = {}
        self.owned = {}
        self.pending = {}
        self.block = {}
        self.refresh = False
        self.notice = ""
        self.uncertain = set()
        self.result = "预演"
        self.epoch = 0
        self.preview = Engine()
        self.features = {}
        self.disable()

    def disable(self):
        self.enabled = False
        self.reset()

    def reset(self):
        self.epoch += 1
        self.engine = Engine()
        self.pending.clear()

    def lost(self):
        self.disable()
        self.catalog = {}
        self.preview = Engine()
        self.features = {}
        if self.owned:
            for a in self.owned.values():
                self.manual(a)
            self.owned.clear()

    def manual(self, a):
        self.uncertain.add((target(a), a["hotkeyID"]))
        self.notice = "请人工核对 " + "  ".join(f"{k} · 恢复热键 {h}" for k, h in sorted(self.uncertain))

    def matches(self, a):
        item = self.catalog.get(a.get("hotkeyID"))
        if not item:
            return False
        if a["kind"] == "expression":
            return item["type"] == "ToggleExpression" and item.get("file") == a["expressionFile"]
        return item["type"] == a.get("type")

    def sample(self, items, f, t, generation, live):
        self.features = f
        hits = self.preview.update(items, f, t)
        if hits:
            self.result = f"{t:.3f}s 预演 · " + ", ".join(r["ruleID"] for r in hits)
        if not self.enabled or not live:
            if self.enabled:
                self.reset()
            return
        if self.engine.last is not None and t * 1000 - self.engine.last > 150.0001:
            self.reset()
        previous = {target(r["action"]) for r in self.engine.active.values()}
        for r in self.engine.update(items, f, t):
            a = r["action"]
            k = target(a)
            if not self.matches(a) or k in previous or k in self.pending:
                continue
            if max(self.block.get(k, 0), self.block.get("*", 0)) > t:
                self.result = "VTS 冷却中，本次不重试"
                continue
            if len(self.pending) >= 8:
                self.result = "队列已满，丢弃动作"
                continue
            self.pending[k] = (t, generation, self.epoch, a)

    def held(self):
        return {
            target(r["action"])
            for r in list(self.engine.active.values())
            if r["action"]["kind"] == "expression" and self.matches(r["action"])
        }

    def pump(self, e, c, closing=False):
        now = time.monotonic()
        mid = e.state.model_id
        if not mid or c.changed or e.model_pending:
            return
        with e.lock:
            if (
                not e.stamp
                or now - e.stamp > 0.15
                or e.test
                or e.sampling
                or e.player
                or e.settings.demo
                or closing
            ):
                self.reset()
            release = next((k for k in self.owned if k not in self.held()), None)
            if release:
                k = release
                a = self.owned.pop(k)
                t, g, epoch = now, e.generation, self.epoch
            elif self.pending:
                k = next(iter(self.pending))
                t, g, epoch, a = self.pending.pop(k)
            elif self.refresh:
                self.refresh = False
                a = None
                k = None
            else:
                return

        def valid():
            return (
                not c.changed
                and e.state.model_id == mid
                and not e.model_pending
                and (
                    release
                    or (
                        self.enabled
                        and e.generation == g
                        and epoch == self.epoch
                        and not e.stop_event.is_set()
                        and not e.test
                        and not e.sampling
                        and not e.player
                        and e.stamp
                        and time.monotonic() - e.stamp <= 0.15
                        and time.monotonic() - t <= 0.25
                    )
                )
            )

        try:
            if a is None:
                d = c.request("HotkeysInCurrentModelRequest", timeout=0.5)
                if not c.changed and d.get("modelLoaded") and d.get("modelID", "").lower() == mid.lower():
                    self.catalog = {
                        i["hotkeyID"]: i
                        for i in d.get("availableHotkeys", [])
                        if i.get("type") in TYPES and i.get("hotkeyID")
                    }
                    self.result = f"可用热键 {len(self.catalog)}"
                else:
                    self.lost()
                return
            if not release and (not valid() or max(self.block.get(k, 0), self.block.get("*", 0)) > now):
                e.stats.add("action_drop")
                return
            model = c.request("CurrentModelRequest", timeout=0.15)
            if not model.get("modelLoaded") or model.get("modelID", "").lower() != mid.lower() or not valid():
                if release:
                    self.manual(a)
                if c.changed or model.get("modelID", "").lower() != mid.lower():
                    c.changed = True
                return
            if not release:
                data = c.request("HotkeysInCurrentModelRequest", timeout=0.15)
                if c.changed or not data.get("modelLoaded") or data.get("modelID", "").lower() != mid.lower():
                    self.lost()
                    return
                self.catalog = {
                    i["hotkeyID"]: i
                    for i in data.get("availableHotkeys", [])
                    if i.get("type") in TYPES and i.get("hotkeyID")
                }
                if not self.matches(a) or not valid():
                    if not self.matches(a):
                        self.disable()
                    self.result = "绑定失效或已超时"
                    return
            if a["kind"] == "hotkey":
                if not valid():
                    return
                d = c.request("HotkeyTriggerRequest", {"hotkeyID": k}, timeout=0.25)
                if d.get("hotkeyID") != k or c.changed or epoch != self.epoch or g != e.generation:
                    self.manual(a)
                    self.disable()
                    return
            else:
                if k in self.owned:
                    return
                d = c.request("ExpressionStateRequest", {"expressionFile": k}, timeout=0.13)
                active = next((x.get("active") for x in d.get("expressions", []) if x.get("file") == k), None)
                if not valid() or d.get("modelID", "").lower() != mid.lower() or type(active) != bool:
                    if release:
                        self.manual(a)
                    return
                if active != bool(release):
                    self.result = "保留用户表情状态"
                    return
                if not release and k not in self.held():
                    return
                if not valid():
                    return
                c.request(
                    "ExpressionActivationRequest",
                    dict(expressionFile=k, active=not release, fadeTime=a["fadeTime"]),
                    timeout=0.15,
                )
                if c.changed:
                    self.manual(a)
                    return
                if not release:
                    self.owned[k] = a
            self.result = ("已恢复 " if release else "已执行 ") + k
        except Exception as exc:
            self.result = str(exc)
            code = getattr(exc, "code", None)
            if release or code is None or code in (600, 601, 650, 651, 652):
                if a:
                    self.manual(a)
            if code in (200, 203):
                self.block["*" if code == 200 else k] = time.monotonic() + (1 if code == 200 else 5)
            else:
                self.disable()
                if code in (201, 202, 204):
                    self.catalog = {}
                    self.refresh = True
                    e.refresh.set()
                if code not in (201, 202, 204, 205, 206, 207, 208, 600, 601, 650, 651, 652):
                    raise
