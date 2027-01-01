"""Secondary Tk workspace. Only tick() consumes worker results."""

import json
import math
import queue
import shutil
import threading
import time
import tkinter as tk
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import replay
import rules
from curves import PRESETS, curve, defaults
from mapping import Settings, oriented, sources
from panels import button, choice, info, label, line
from profiles import PERSON, subset, unique
from recording import Clip, check


def put(box, value):
    box.delete("1.0", "end")
    box.insert("1.0", json.dumps(value, indent=2, ensure_ascii=False))


def entry(row, value="", width=9):
    box = ttk.Entry(row, width=width)
    box.insert(0, value)
    box.pack(side="left", padx=3)
    return box


class Studio:
    def __init__(self, app):
        self.app = app
        self.e = app.engine
        self.directory = app.storage.directory / "recordings"

        self.win = w = tk.Toplevel(app.root)
        w.title("动作工坊 · 0.8.0")
        w.geometry(f"{min(w.winfo_screenwidth() - 80, 980)}x{min(w.winfo_screenheight() - 120, 760)}+30+30")
        w.protocol("WM_DELETE_WINDOW", w.withdraw)
        w.bind("<MouseWheel>", self.wheel, add="+")
        self.jobs = queue.SimpleQueue()
        self.cancel = threading.Event()
        self.busy = False
        self.old = None
        self.guide = None
        self.snap = None
        self.inputs = {}
        self.library = {}
        self.points = []
        self.catalog = None
        self.last_rec = None
        self.progress = ""
        row = line(w)
        button(row, "停止连接", app.stop)
        button(row, "停止自动触发", self.disable)
        button(row, "取消后台任务", self.abort)
        self.badge = tk.StringVar()
        ttk.Label(row, textvariable=self.badge, foreground="#ff7777").pack(side="left")
        self.message = info(w)
        book = ttk.Notebook(w)
        book.pack(fill="both", expand=True)
        for title, builder in [
            ("头部三轴", self.head),
            ("响应曲线", self.axes),
            ("眼嘴与身体", self.fine),
            ("动作规则", self.rule_page),
            ("录制库", self.record_page),
            ("回放与对比", self.replay_page),
        ]:
            builder(app.scroll_page(book, title))
        self.sync()

    def wheel(self, event):
        node = event.widget
        if isinstance(node, (ttk.Combobox, tk.Text, tk.Listbox)):
            return
        while node is not None:
            if isinstance(node, tk.Canvas) and node.cget("yscrollcommand"):
                node.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return
            node = getattr(node, "master", None)

    def safe(self, fn):
        def run(*args):
            try:
                return fn()
            except Exception as exc:
                self.message.set(str(exc))

        return run

    def head(self, p):
        self.signal = info(p)
        row = line(p)
        button(row, "引导检测 ≥5°", lambda: setattr(self, "guide", set()))
        button(row, "读取当前模型输出", self.e.inspect.set)
        label(row, "单轴 ±15° 测试见主窗口动作测试")
        self.head_rows = []
        self.head_labels = []
        for k in "XYZ":
            v = tk.StringVar()
            box = ttk.Label(p, textvariable=v, wraplength=795)
            box.pack(anchor="w", pady=4)
            self.head_rows.append(v)
            self.head_labels.append(box)
        self.diag = info(p)
        self.raw = info(p)
        label(line(p), "成功注入只代表 VTS 已接受请求。模型绑定与输出需要另行检查。")

    def axes(self, p):
        row = line(p)
        self.axis = choice(row, "XYZ", 5)
        self.axis.bind("<<ComboboxSelected>>", lambda _: self.load_axis())
        for name in PRESETS:
            button(row, name, lambda k=name: self.preset(k))
        button(row, "撤销编辑", self.load_axis)
        button(row, "恢复单轴", lambda: self.preset("线性"))
        row = line(p)
        label(row, "增益")
        self.gain = entry(row)
        label(row, "中心死区 °")
        self.dead = entry(row)
        button(row, "保存单轴", self.safe(self.save_axis))
        button(row, "复制到三轴", self.safe(lambda: self.save_axis(True)))
        button(row, "撤销上次保存", self.safe(self.undo))
        self.independent = info(p)
        self.plot = tk.Canvas(p, height=222, width=480, bg="#101721", takefocus=True)
        self.plot.pack(anchor="w")
        self.plot.bind("<Button-1>", self.pick)
        self.plot.bind("<B1-Motion>", self.drag)
        self.plot.bind("<Double-1>", self.insert)
        self.plot.bind("<Key>", self.key)
        self.coords = info(p)
        label(line(p), "横轴输入 / 纵轴输出，单位为度。双击增加节点，拖动或方向键微调，Delete 删除。")

    def preset(self, k):
        self.points = deepcopy(PRESETS[k])
        self.index = 1
        for box, v in ((self.gain, 1), (self.dead, 0.4 if k == "稳定" else 0)):
            box.delete(0, "end")
            box.insert(0, v)

    def load_axis(self):
        self.preset("线性")
        a = defaults(self.app.settings)["axes"]
        self.independent.set("各轴独立" if a["X"] != a["Y"] or a["X"] != a["Z"] else "三轴设置相同")
        cfg = a[self.axis.get()]
        self.points = deepcopy(cfg["points"])
        for box, k in ((self.gain, "gain"), (self.dead, "deadzoneDeg")):
            box.delete(0, "end")
            box.insert(0, str(cfg[k]))

    def pick(self, e):
        self.plot.focus_set()
        self.index = min(
            range(len(self.points)),
            key=lambda i: math.hypot(e.x - 16 - 15 * self.points[i][0], e.y - 201 + 6 * self.points[i][1]),
        )

    def insert(self, e):
        x = round((e.x - 16) / 15, 1)
        for i, (a, b) in enumerate(zip(self.points, self.points[1:]), 1):
            if a[0] < x < b[0] and len(self.points) < 12:
                self.index = i
                self.points.insert(i, [x, a[1]])
                self.drag(e)
                return

    def drag(self, e):
        self.move((e.x - 16) / 15, (201 - e.y) / 6)

    def move(self, x, y):
        i = self.index
        if not i:
            return
        a = self.points[i - 1]
        b = self.points[i + 1] if i + 1 < len(self.points) else [30.1, 30]
        self.points[i] = [
            round(max(a[0] + 0.1, min(b[0] - 0.1, x)), 1) if i + 1 < len(self.points) else 30,
            round(max(a[1], min(b[1], y)), 1),
        ]

    def key(self, e):
        x, y = self.points[self.index]
        if e.keysym == "Delete" and 0 < self.index < len(self.points) - 1:
            self.points.pop(self.index)
        else:
            self.move(
                x + 0.1 * ((e.keysym == "Right") - (e.keysym == "Left")),
                y + 0.1 * ((e.keysym == "Up") - (e.keysym == "Down")),
            )

    def chart(self, raw):
        c = self.plot
        c.delete("all")
        for i in range(0, 31, 5):
            c.create_line(16 + i * 15, 21, 16 + i * 15, 201, fill="#2a3643")
            c.create_line(16, 201 - i * 6, 466, 201 - i * 6, fill="#2a3643")
            c.create_text(16 + i * 15, 211, text=i, fill="white")
        c.create_line(
            *[a for x, y in self.points for a in (16 + 15 * x, 201 - 6 * y)], fill="#78dcc9", width=2
        )
        for i, (x, y) in enumerate(self.points):
            x, y = 16 + x * 15, 201 - y * 6
            c.create_oval(x - 5, y - 5, x + 5, y + 5, fill="orange" if i == self.index else "white")
        self.coords.set(f"选中节点 {self.points[self.index]}   ·   {self.points}")
        if raw:
            try:
                deg = math.degrees(oriented(raw, self.app.settings)["XYZ".index(self.axis.get())])
                u = min(30, max(0, abs(deg) - float(self.dead.get())) * float(self.gain.get()))
                x = 16 + 15 * u
                y = 201 - 6 * curve(u, dict(points=self.points, gain=1, deadzoneDeg=0))
                c.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#ff5370")
            except ValueError:
                pass

    def apply(self, **fields):
        s = replace(self.app.read_settings(), **fields)
        cfg = defaults(s)
        s = replace(
            s,
            head_gain=cfg["axes"]["X"]["gain"],
            blink_gain=cfg["eyes"]["left"]["blinkGain"],
            eye_open_gain=cfg["eyes"]["left"]["openGain"],
        )
        s.validate()
        self.app.settings = s
        self.app.sync()
        check(self.app.save(), "生效但未保存，请查看日志")
        self.message.set("已保存到当前档案 · 规则已回预演")

    def save_axis(self, all_axes=False):
        axes = defaults(self.app.settings)["axes"]
        self.old = deepcopy(axes)
        for k in "XYZ" if all_axes else self.axis.get():
            axes[k] = dict(
                gain=float(self.gain.get()), deadzoneDeg=float(self.dead.get()), points=deepcopy(self.points)
            )
        self.apply(axes=axes)

    def undo(self):
        check(self.old, "没有可撤销的保存")
        self.apply(axes=self.old)
        self.old = None

    def fine(self, p):
        def fields(group, *items):
            row = line(p)
            for name, k in items:
                path = group + "." + k if group else k
                val = self.value(self.all_values(Settings()), path)
                v = tk.BooleanVar() if type(val) == bool else tk.StringVar()
                self.inputs[path] = (v, bool if type(val) == bool else int if k.endswith("Ms") else float)
                if type(val) == bool:
                    ttk.Checkbutton(row, text=name, variable=v).pack(side="left")
                else:
                    label(row, name)
                    ttk.Entry(row, textvariable=v, width=7).pack(side="left", padx=(0, 9))
            return row

        fields(
            "stability",
            ("静止稳定", "enabled"),
            ("窗口 ms", "windowMs"),
            ("锁定 °", "lockDeg"),
            ("解锁 °", "unlockDeg"),
            ("释放 °/s", "releaseDps"),
        )
        fields(
            "", ("恢复 ms", "recoveryMs"), ("口型增强（估算）", "mouthEnhanced"), ("微表情 0–1", "microGain")
        )
        fields("mouthGate", ("闭嘴门限", "enabled"), ("闭合", "close"), ("张开", "open"))
        for side, name in zip(("left", "right"), "左右"):
            row = fields("eyes." + side, (name + "眼眨眼", "blinkGain"), ("睁眼", "openGain"))
            button(row, "恢复单眼", lambda x=side: self.eye(x))
            button(row, "联动左右", lambda x=side: self.eye(x, True))
        fields("eyes", ("视线死区", "gazeDeadzone"), ("闭眼保持 ms", "holdClosedMs"))
        label(line(p), "以模型左右为准，强制同步将抹平单眼差异。身体与呼吸需扩展或仅自定义模式。")
        for k in "XYZ":
            row = fields("body.axes." + k, ("LLFBody" + k, "enabled"), ("比例 ±1", "ratio"))
            label(row, "→ ParamBodyAngle" + k + "   ±10°")
        fields("body", ("跟随 ms", "followMs"), ("回正 ms", "returnMs"))
        fields("body.breath", ("LLFBreath → ParamBreath", "enabled"), ("次/分", "bpm"), ("幅度", "amplitude"))
        row = line(p)
        button(row, "应用并保存", self.safe(self.save_fields))
        button(row, "还原编辑", self.sync)
        button(row, "恢复本页默认", lambda: self.load_fields(Settings()))

    def eye(self, side, link=False):
        for k, v in (("blinkGain", "1.2"), ("openGain", "1")):
            other = "left" if side == "right" else "right"
            suffix = "." + k
            self.inputs["eyes." + (other if link else side) + suffix][0].set(
                self.inputs["eyes." + side + suffix][0].get() if link else v
            )

    def value(self, d, path):
        for k in path.split("."):
            d = d[k]
        return d

    def all_values(self, s):
        return deepcopy(defaults(s) | subset(s, ("recoveryMs", "microGain", "mouthEnhanced")))

    def load_fields(self, s):
        for path, (v, _) in self.inputs.items():
            v.set(self.value(self.all_values(s), path))

    def save_fields(self):
        d = self.all_values(self.app.settings)
        d.pop("axes")
        for path, (var, typ) in self.inputs.items():
            *parts, k = path.split(".")
            node = d
            for part in parts:
                node = node[part]
            node[k] = typ(var.get())
        self.apply(**d)
        from body import channels

        if self.app.settings.mode == "compat" and channels(d["body"]):
            self.message.set("设置已保存 · 身体与呼吸仅在扩展或仅自定义模式输出")

    def sync(self):
        self.load_axis()
        self.load_fields(self.app.settings)
        if getattr(self, "scope", None) != (self.app.profiles.model, self.app.person.get()):
            self.old = self.snap = None
        self.scope = (self.app.profiles.model, self.app.person.get())
        self.list_rules()

    def rule_page(self, p):
        row = line(p)
        self.kind = choice(row, rules.TEMPLATES)
        button(row, "新建模板", lambda: self.edit_rule(rules.template(self.kind.get())))
        self.rule = choice(row, ["未选择"], 17)
        self.rule.bind(
            "<<ComboboxSelected>>", lambda _: self.edit_rule(self.app.settings.rules[self.rule.current()])
        )
        row = line(p)
        button(row, "克隆", self.safe(self.clone))
        button(row, "删除", self.safe(lambda: self.save_rule(True)))
        button(row, "启用 / 禁用", self.safe(self.toggle))
        label(line(p), "可编辑 JSON 阈值、持续时间、优先级和组名。wink 交换 Left / Right 可切换真人侧。")
        self.editor = tk.Text(
            p, height=11, width=51, bg="#101721", fg="white", insertbackground="white", undo=True
        )
        self.editor.pack(fill="x")
        row = line(p)
        button(row, "刷新模型热键", lambda: setattr(self.e.actions, "refresh", True))
        self.hotkey = choice(row, ["仅预演"], 31)
        self.hotkey.bind("<<ComboboxSelected>>", lambda _: self.message.set(self.hotkey.get()))
        self.hold = tk.BooleanVar()
        ttk.Checkbutton(row, text="按住型表情", variable=self.hold).pack(side="left")
        row = line(p)
        button(row, "写入所选目标", self.safe(self.bind))
        button(row, "保存规则", self.safe(self.save_rule))
        button(row, "允许本次会话触发", self.safe(self.enable))
        button(row, "恢复本次表情", self.disable)
        self.rule_info = info(p)
        self.edit_rule(rules.template("tongue"))

    def list_rules(self):
        self.rule.configure(values=[r["ruleID"] for r in self.app.settings.rules])
        if self.app.settings.rules:
            self.rule.current(0)
            self.edit_rule(self.app.settings.rules[0])
        else:
            self.rule.set("")
            self.edit_rule(rules.template("tongue"))

    def edit_rule(self, r):
        put(self.editor, r)

    def read_rule(self):
        return json.loads(self.editor.get("1.0", "end"), object_pairs_hook=unique)

    def clone(self):
        r = self.read_rule()
        r.update(ruleID=r["ruleID"] + "_copy", action={"kind": "preview"})
        self.edit_rule(r)

    def toggle(self):
        r = self.read_rule()
        r["enabled"] = not r["enabled"]
        self.edit_rule(r)
        self.save_rule()

    def bind(self):
        r = self.read_rule()
        a = dict(kind="preview")
        if self.hotkey.current() > 0:
            h = list(self.catalog.values())[self.hotkey.current() - 1]
            if self.hold.get():
                check(h["type"] == "ToggleExpression", "请选择表情切换热键")
                a = dict(kind="expression", expressionFile=h["file"], hotkeyID=h["hotkeyID"], fadeTime=0.2)
            else:
                a = dict(kind="hotkey", hotkeyID=h["hotkeyID"], type=h["type"])
        r["action"] = a
        self.edit_rule(r)

    def save_rule(self, delete=False):
        r = self.read_rule()
        rules.validate([r])
        if not delete and r["action"]["kind"] != "preview":
            check(self.app.profiles.model and self.e.actions.matches(r["action"]), "请选择当前模型可用热键")
        items = [x for x in self.app.settings.rules if x["ruleID"] != r["ruleID"]]
        if not delete:
            items.append(r)
        self.apply(rules=items)
        if not delete:
            self.rule.current(len(items) - 1)
            self.edit_rule(r)

    def enable(self):
        e = self.e
        with e.lock:
            check(
                e.state.connected
                and e.state.model_id
                and e.state.model_id == self.app.profiles.model
                and not e.player
                and not e.settings.demo
                and not e.model_pending
                and e.stamp
                and time.monotonic() - e.stamp < 0.15,
                "需要实时手机和当前模型",
            )
            items = [
                r["action"] for r in e.settings.rules if r["enabled"] and r["action"]["kind"] != "preview"
            ]
            check(items and all(e.actions.matches(a) for a in items), "没有有效绑定或部分目标需要重选")
            e.actions.reset()
            e.actions.enabled = True

    def disable(self):
        with self.e.lock:
            self.e.actions.disable()
        self.message.set("已停止自动触发，等待确认释放本次持有的表情")

    def abort(self):
        self.cancel.set()
        if self.e.player:
            self.e.player.pause()

    def background(self, fn, done):
        check(not self.busy, "后台任务进行中")
        self.busy = True
        self.cancel = threading.Event()
        self.progress = "处理中…"

        def work():
            try:
                self.jobs.put((done, fn()))
            except Exception as exc:
                self.jobs.put((None, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def record_page(self, p):
        row = line(p)
        button(row, "开始录制", self.safe(self.record))
        button(row, "暂停 / 继续", self.safe(self.pause_record))
        button(row, "结束并保存", self.e.finish_recording)
        self.rec = info(p)
        label(line(p), "仅保存 61 路原始动作。回放按当前档案重新计算，分享前请确认个人动作数据可以公开。")
        self.files = tk.Listbox(p, height=8, exportselection=False)
        self.files.pack(fill="x")
        row = line(p)
        for title, cmd in [
            ("刷新库", self.refresh),
            ("打开选中", lambda: self.open_file(self.selected())),
            ("外部片段", self.external),
            ("恢复临时片段", self.recover),
            ("重命名", self.rename),
            ("另存", self.copy),
            ("删除", self.delete),
        ]:
            if title == "重命名":
                row = line(p)
            button(row, title, self.safe(cmd))
        button(
            line(p),
            "打开随附合成样例",
            self.safe(lambda: self.open_file(Path(__file__).parent / "docs/examples/head-motion.llf.jsonl")),
        )
        self.library_text = info(p)
        self.refresh()

    def record(self):
        check(not self.app.draft and not self.busy, "请先结束校准或后台任务")
        self.e.record()
        self.last_rec = self.e.recorder

    def pause_record(self):
        with self.e.lock:
            check(self.e.recording, "没有录制任务")
            self.e.recorder.pause(time.monotonic_ns())

    def refresh(self):
        self.files.delete(0, "end")
        self.library = []
        if self.directory.exists():
            for p in sorted(self.directory.iterdir()):
                if p.name.endswith((".llf.jsonl", ".llf.jsonl.part")) and p.is_file() and not p.is_symlink():
                    self.library.append(p)
                    try:
                        with p.open("rb") as f:
                            f.seek(max(0, p.stat().st_size - 1024))
                            d = json.loads(f.read().splitlines()[-1])
                            note = f"{d['durationUs'] / 1e6:.2f}s  {d['frames']} 帧 · {d['segments']} 段" + (
                                " · 已恢复" if d["recovered"] else ""
                            )
                    except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError):
                        note = "临时 / 待核验"
                    self.files.insert("end", p.name + "    " + note)

    def selected(self):
        check(
            self.files.curselection() and not self.e.recording and not self.busy, "请选择库中文件并结束写盘"
        )
        p = self.library[self.files.curselection()[0]]
        check(
            p.is_file()
            and not p.is_symlink()
            and p.resolve().parent == self.directory.resolve()
            and (not self.e.player or p != self.e.player.clip.path),
            "文件不可用或仍在播放，请先关闭片段",
        )
        return p

    def rename(self):
        p = self.selected()
        name = simpledialog.askstring("重命名", "新名称（无扩展名）", parent=self.win)
        if name:
            check(all(c.isalnum() or c in "-_" for c in name), "只使用文字、数字、- 或 _")
            dest = p.with_name(name + (".llf.jsonl.part" if p.suffix == ".part" else ".llf.jsonl"))
            check(not dest.exists(), "文件已存在")
            p.rename(dest)
            self.refresh()

    def copy(self):
        p = self.selected()
        dest = filedialog.asksaveasfilename(parent=self.win, initialfile=p.name)
        if dest:

            def work():
                with p.open("rb") as f, open(dest, "xb") as g:
                    shutil.copyfileobj(f, g)

            self.background(work, lambda _: self.message.set("已另存"))

    def delete(self):
        p = self.selected()
        if messagebox.askyesno("永久删除", p.name, parent=self.win):
            p.unlink()
            self.refresh()

    def recover(self):
        p = self.selected()
        check(p.suffix == ".part", "仅支持恢复临时片段")

        def done(c):
            if messagebox.askyesno(
                "另存恢复片段",
                f"可恢复 {c.info['frames']} 帧，已知缺失至少 {c.info['dropped']} 帧。原件保留。",
                parent=self.win,
            ):
                self.background(lambda: c.recover(self.directory), lambda _: self.refresh())

        self.background(lambda: Clip(p, True, self.cancel), done)

    def external(self):
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("LLF", "*.llf.jsonl")])
        if path:
            self.open_file(Path(path))

    def open_file(self, path):
        check(
            not self.e.running and not self.e.recording and not self.e.player,
            "先停止连接、结束录制并关闭旧片段",
        )
        check(path.name.endswith(".llf.jsonl"), "仅打开已完成的 .llf.jsonl 文件")
        self.background(lambda: Clip(path, cancel=self.cancel), self.loaded)

    def loaded(self, clip):
        check(not self.e.running and not self.e.recording, "请先停止手机连接")
        self.app.demo_var.set(False)
        self.e.actions.disable()
        self.e.latest = None
        self.e.test = None
        self.e.invalidate()
        self.e.player = replay.Player(clip, self.pair(clip))
        self.app.demo_check.configure(state="disabled")
        self.speed.current(0)
        self.slider.configure(to=clip.info["durationUs"] / 1e6)
        self.stop_at.delete(0, "end")
        self.stop_at.insert(0, str((clip.info["durationUs"] + 1) / 1e6))
        self.library_text.set(
            f"{clip.path.name} · {clip.info['frames']} 帧 · {clip.orientation} · 请进入回放与对比"
        )
        self.message.set("已打开，请进入回放与对比。重新连接 VTS 后请重新计算档案。")

    def pair(self, clip):
        p = self.app.profiles
        person = p.data["people"][p.data["activePerson"]]
        s = replace(
            self.app.settings,
            **(subset(Settings(), PERSON) | person.get(clip.orientation, {})),
            phone_orientation=clip.orientation,
            demo=False,
        )
        a = replace(self.snap, **subset(s, PERSON), phone_orientation=clip.orientation) if self.snap else s
        diff = [k for k, v in asdict(s).items() if getattr(s, k) != getattr(a, k)]
        self.difference.set(
            ("缺同向校准，使用中性基准 · " if clip.orientation not in person else "")
            + "差异字段 "
            + (", ".join(diff) or "无")
        )
        return a, s

    def replay_page(self, p):
        row = line(p)
        for title, cmd in [
            ("播放", lambda: self.player().play()),
            ("暂停", lambda: self.player().pause()),
            ("停止", lambda: self.player().seek()),
            ("单步", lambda: self.player().seek(self.player().t, True)),
            ("关闭片段", self.close_file),
            ("连接 VTS", self.connect),
        ]:
            if title == "关闭片段":
                row = line(p)
            button(row, title, self.safe(cmd))
        label(row, "倍速")
        self.speed = choice(row, ["1", "0.25", "0.5", "1.5", "2"], 6)
        self.speed.bind("<<ComboboxSelected>>", self.safe(self.rate))
        self.slider = ttk.Scale(p, from_=0, to=1)
        self.slider.pack(fill="x")
        self.dragging = False
        self.slider.bind("<ButtonPress-1>", lambda _: self.begin_seek())
        self.slider.bind("<ButtonRelease-1>", self.safe(self.end_seek))
        self.slider.bind("<KeyRelease>", self.safe(self.end_seek))
        row = line(p)
        label(row, "选区 秒")
        self.start_at = entry(row, "0")
        self.stop_at = entry(row, "1")
        button(row, "区间循环", self.safe(self.loop))
        button(row, "解除循环", self.safe(lambda: setattr(self.player(), "loop", None)))
        row = line(p)
        button(row, "保存 A 快照", self.safe(self.snapshot))
        button(row, "当前为 B · 重算", self.safe(self.recompute))
        row = line(p)
        self.side = choice(row, ["A", "B"], 4)
        button(row, "发送至当前模型", self.safe(self.send))
        button(row, "仅本地", self.safe(lambda: setattr(self.player(), "send", False)))
        self.column = choice(row, replay.COLUMNS, 21)
        row = line(p)
        button(row, "原始 CSV", self.safe(lambda: self.csv(False)))
        button(row, "对比 CSV", self.safe(lambda: self.csv(True)))
        self.difference = info(p)
        self.media = info(p)
        self.wave = tk.Canvas(p, height=136, bg="#101721")
        self.wave.pack(fill="x")
        row = line(p)
        button(row, "静止区统计", self.safe(lambda: self.measure(False)))
        button(row, "阶跃统计", self.safe(lambda: self.measure(True)))
        self.report = info(p)
        self.report.set("需标注静止或阶跃区间才能计算。A 为青色，B 为橙色，最近 5 秒。")

    def player(self):
        check(self.e.player, "请先到录制库打开片段")
        return self.e.player

    def begin_seek(self):
        if self.e.player:
            self.e.player.pause()
            self.dragging = True

    def end_seek(self):
        self.dragging = False
        self.player().seek(round(self.slider.get() * 1e6))

    def connect(self):
        self.player()
        check(not self.e.running, "已连接或正在退出")
        self.app.demo_var.set(False)
        self.app.start()

    def close_file(self):
        check(not self.e.running and not self.busy, "请先停止连接和后台任务")
        p = self.player()
        p.closed = True
        self.e.player = None
        self.e.invalidate()
        self.app.demo_check.configure(state="normal")
        self.library_text.set("片段已关闭")

    def snapshot(self):
        self.snap = self.app.settings
        self.e.baseline = self.snap
        from mapping import Mapper

        self.e.comparison = Mapper()
        self.message.set("已记录 A，修改参数后以当前设置为 B")

    def recompute(self):
        p = self.player()
        with p.lock:
            p.settings = self.pair(p.clip)
            p.seek(p.t)

    def send(self):
        e = self.e
        if not e.player:
            with e.lock:
                check(
                    e.baseline and e.state.connected and e.state.model_id and not e.model_pending,
                    "需要先保存实时 A 快照并载入模型",
                )
                e.live_side = self.side.current()
                e.actions.disable()
                e.generation += 1
                e.state.values = {}
                e.held_values = {}
                e.wake.set()
                self.message.set("实时输出 " + "AB"[e.live_side] + " · 自动触发已关闭")
                return
        p = self.player()
        with e.lock, p.lock:
            check(
                p.playing and not p.busy and e.state.connected and e.state.model_id and not e.model_pending,
                "需要先播放并连接已加载的模型",
            )
            check(p.settings == self.pair(p.clip), "档案已变更，请重算后再播放")
            p.send = False
            e.generation += 1
            p.side = self.side.current()
            p.send = True

    def rate(self):
        p = self.player()
        with p.lock:
            p.clock.rate(float(self.speed.get()), time.monotonic_ns())

    def selection(self):
        a, b = [round(float(x.get()) * 1e6) for x in (self.start_at, self.stop_at)]
        check(0 <= a < b <= self.player().clip.info["durationUs"] + 1, "选区超出片段")
        return a, b

    def loop(self):
        p = self.player()
        a, b = self.selection()

        def work():
            n = 0
            for row in p.clip.rows():
                if self.cancel.is_set():
                    raise InterruptedError("已取消")
                if row["t"] >= b:
                    break
                if row["t"] >= a:
                    n += 1
                if n == 2:
                    return
            raise ValueError("循环区间至少两帧")

        def done(_):
            p.loop = a, b
            p.seek(a)
            self.message.set("已设循环 · 再按播放")

        self.background(work, done)

    def csv(self, compare):
        p = self.player()
        settings = p.settings if compare else None
        columns = []
        if compare:
            names = simpledialog.askstring(
                "对比列", "用逗号分隔输入 ID", initialvalue=self.column.get(), parent=self.win
            )
            if not names:
                return
            columns = [k.strip() for k in names.split(",")]
        path = filedialog.asksaveasfilename(
            parent=self.win, defaultextension=".csv", filetypes=[("CSV", "*.csv")]
        )
        if path:
            self.background(
                lambda: replay.export(
                    p.clip,
                    path,
                    settings,
                    columns,
                    self.cancel,
                    lambda v: setattr(self, "progress", f"导出 {v:.0%}"),
                ),
                lambda _: self.message.set("CSV 已保存"),
            )

    def measure(self, step):
        p = self.player()
        key = self.column.get()
        a, b = self.selection()
        annotation = None
        if step:
            value = simpledialog.askstring("标注", "上升秒,回零秒,基线值,目标值", parent=self.win)
            if not value:
                return
            t, u, x, y = map(float, value.split(","))
            check(a <= t * 1e6 < u * 1e6 < b and x != y and math.isfinite(x - y), "无效阶跃标注")
            annotation = (t * 1e6, u * 1e6, x, y)

        def done(results):
            self.report.set(
                "标准差 / t90 ms / 过冲 / 回零 ms   "
                + "   ".join(
                    side
                    + " "
                    + " / ".join(
                        "无法计算" if d[k] is None else f"{d[k]:.4g}"
                        for k in ("sigma", "t90", "overshoot", "back")
                    )
                    for side, d in zip("AB", results)
                )
            )

        settings = p.settings
        self.background(lambda: replay.metrics(p.clip, settings, key, a, b, annotation, self.cancel), done)

    def tick(self, state):
        while not self.jobs.empty():
            done, value = self.jobs.get()
            self.busy = False
            self.progress = ""
            if done and not self.cancel.is_set():
                self.safe(lambda: done(value))()
            else:
                self.message.set("已取消" if done else value)
        e = self.e
        a = e.actions
        r = e.recorder
        p = e.player
        if r and not e.recording and self.last_rec:
            self.last_rec = None
            self.message.set(r.error or "已保存 " + r.path.name)
            self.refresh()
        if not self.win.winfo_viewable():
            return
        self.badge.set(
            ("● 暂停录制 " if e.recording and r.paused is not None else "● 录制中 " if e.recording else "")
            + ("自动触发 " if a.enabled else "预演 ")
            + self.progress
        )
        if r:
            self.rec.set(
                f"{max(0, r.t) / 1e6:.2f}s · 接纳 {r.seq} · 落盘 {r.frames} · 漏写 {r.dropped} · {r.size / 1048576:.2f} MiB · 队列峰值 {r.high}  "
                + r.error
            )
        if self.catalog != a.catalog:
            self.catalog = a.catalog.copy()
            self.hotkey.configure(
                values=["仅预演"] + [f"{x.get('name')} · {x['type']} · {k}" for k, x in self.catalog.items()]
            )
            self.hotkey.current(0)
        lines = [a.result + " " + a.notice]
        for rule in e.settings.rules:
            k = rule["ruleID"]
            values = " ".join(
                f"{c['feature']} {a.features.get(c['feature'], '—')} / {c['enter']}"
                for c in rule["conditions"]
            )
            lines.append(f"{k} · {a.preview.status.get(k, '—')} · " + values)
        self.rule_info.set("\n".join(lines))
        now = time.monotonic()
        live = not p and not e.settings.demo and state.last_received and now - state.last_received < 0.25
        self.signal.set(
            e.head.status + " · 峰峰值 ° " + " / ".join(f"{x:.2f}" for x in e.head.span)
            if live
            else "回放"
            if p
            else state.phone
        )
        raw = state.raw
        if p and p.current:
            raw = dict(zip(replay.BLENDSHAPES, p.current[0]["v"]))
        self.chart(raw)
        self.raw.set(
            "原始   "
            + "   ".join(
                f"{k} {raw[k]:.3f}"
                for k in ("EyeBlinkLeft", "EyeBlinkRight", "JawOpen", "TongueOut")
                if k in raw
            )
        )
        snap = p.current[1][p.side] if p and p.current else state.values
        s = p.settings[p.side] if p else e.settings
        for i, (axis, src, var) in enumerate(zip("XYZ", sources(s), self.head_rows)):
            k = "FaceAngle" + axis
            offset = s.head_zero[("HeadYaw", "HeadPitch", "HeadRoll").index(src)]
            val = raw.get(src)
            before = "—" if val is None else f"{val:.5f} rad / {math.degrees(val):.2f}°"
            after = f"{snap[k]:.2f}°" if k in snap else "—"
            if (
                live
                and val is not None
                and self.guide is not None
                and abs(math.degrees(oriented(raw, s)[i])) >= 5
            ):
                self.guide.add(axis)
            status = "—"
            if s.mode == "custom":
                status = "输出模式未包含"
            elif not state.model_id:
                status = "模型未载入"
            elif "454" in state.vts:
                status = "占用"
            elif k not in e.ranges:
                status = "缺失"
            elif k in e.last_sent:
                status = f"{e.last_sent[k]:.2f}° ({now - e.sent_time:.1f}s 前)"
            model = next((v for v in e.outputs if v.get("name") == s.notes.get(k, "ParamAngle" + axis)), None)
            output = (
                f"{model['name']} {model.get('value', '—')} ({now - e.inspect_time:.1f}s 前)"
                if model
                else "待检查绑定"
            )
            self.head_labels[i].configure(
                foreground="#8793a0"
                if val is None or not p and not e.settings.demo and not live
                else "#78dcc9"
            )
            var.set(
                f"{axis} · {src} {before}    零点 {math.degrees(offset):.2f}°    处理 {after}    注入 {status}    模型 {output}"
            )
        self.diag.set(
            f"接纳 / 映射 / 注入序号 {state.received} / {e.mapped_seq} / {e.injected_seq} · 映射跳过 {e.skipped} · 引导通过 {''.join(sorted(self.guide or [])) or '—'}"
        )
        if p:
            if not self.dragging:
                self.slider.set(p.t / 1e6)
            self.media.set(
                f"{p.t / 1e6:.3f}s · "
                + (p.error or ("缓冲中" if p.busy else "播放" if p.playing else "暂停"))
                + (" · 发送 " + "AB"[p.side] if p.send else " · 本地")
                + " · 预演 μs "
                + str(list(p.events)[-3:])
            )
        else:
            self.media.set("实时对比 · A 快照 / B 当前 · 选中输出 " + "AB"[e.live_side])
        c = self.wave
        c.delete("all")
        k = self.column.get()
        rows = list(p.history if p else e.history)
        if rows:
            limit = 30 if k.startswith("Face") else 10 if k.startswith("LLFBody") else 1
            for i, color in enumerate(("#78dcc9", "#ffb063")):
                pts = [
                    (c.winfo_width() * (1 + (t - rows[-1][0]) / 5e6), 68 - v[i][k] * 54 / limit)
                    for t, v in rows
                    if k in v[i]
                ]
                if len(pts) > 1:
                    c.create_line(*pts, fill=color, width=2)
                if k in rows[-1][1][i]:
                    c.create_text(65 + 165 * i, 10, text=f"{'AB'[i]} {rows[-1][1][i][k]:.4f}", fill=color)
