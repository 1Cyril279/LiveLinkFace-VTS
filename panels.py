"""Tk panels for diagnostics, calibration and model-specific settings."""

import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from mapping import FAST
from profiles import PERSON, STEPS, Profiles, calibrate_step, subset
from protocol import BLENDSHAPES, CHANNELS, EXPRESSIONS

MODES = {"compat": "兼容 · 默认输入", "extended": "扩展 · 默认和勾选项", "custom": "仅自定义"}
GROUP_NAMES = ("头部", "视线", "眼睑", "眉毛与笑眼", "嘴型", "吐舌", "鼓腮")
ACTIONS = {
    "左眨眼": {"EyeOpenLeft": (1, 0), "LLFEyeBlinkLeft": (0, 1)},
    "右眨眼": {"EyeOpenRight": (1, 0), "LLFEyeBlinkRight": (0, 1)},
    "吐舌": {"TongueOut": (0, 1), "LLFTongueOut": (0, 1), "LLFExprTongue": (0, 1)},
    "鼓腮": {"CheekPuff": (0, 1), "LLFCheekPuff": (0, 1)},
    "嘟嘴": {"LLFMouthPucker": (0, 1), "LLFExprRound": (0, 1)},
    "张嘴": {"MouthOpen": (0, 1), "LLFJawOpen": (0, 1)},
}


ACTIONS.update({f"头部 {x} {v:+}°": {"FaceAngle" + x: (0, v)} for x in "XYZ" for v in (15, -15)})


def line(parent):
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=3)
    return row


def label(row, text):
    ttk.Label(row, text=text).pack(side="left", padx=(0, 6))


def button(row, text, cmd):
    b = ttk.Button(row, text=text, command=cmd, style="Compact.TButton")
    b.pack(side="left", padx=3)
    return b


def choice(row, items, width=16):
    box = ttk.Combobox(row, values=tuple(items), state="readonly", width=width)
    box.current(0)
    box.pack(side="left", padx=4)
    return box


def info(parent):
    var = tk.StringVar()
    ttk.Label(parent, textvariable=var, wraplength=795, foreground="#78dcc9").pack(anchor="w", pady=4)
    return var


class Panels:
    def scroll_page(self, book, title, minimum=0):
        shell = ttk.Frame(book)
        book.add(shell, text=title)
        canvas = tk.Canvas(shell, bg="#151c25", highlightthickness=0, width=1, height=1)
        page = ttk.Frame(canvas, padding=9)
        item = canvas.create_window(0, 0, window=page, anchor="nw")
        bar = ttk.Scrollbar(shell, command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        def resize(_):
            canvas.itemconfigure(
                item,
                width=canvas.winfo_width(),
                height=max(minimum, page.winfo_reqheight(), canvas.winfo_height()),
            )
            canvas.configure(scrollregion=canvas.bbox("all"))

        canvas.bind("<Configure>", resize)
        page.bind("<Configure>", resize)

        def wheel(event):
            if str(event.widget).startswith(str(page)) and not isinstance(event.widget, ttk.Combobox):
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        self.root.bind("<MouseWheel>", wheel, add="+")
        return page

    def panels(self, book):
        self.engine.manage_models = True
        self.draft = self.pending_step = None
        self.last_raw = {}
        self.activity = {}
        self.live_model = info(self.source_parent)

        def tab(text):
            page = ttk.Frame(book, padding=9)
            book.add(page, text=text)
            return page

        p = tab("实时与诊断")
        self.stats_text = info(p)
        row = line(p)
        self.group = choice(
            row,
            [
                "全部",
                "Eye",
                "Jaw",
                "Mouth",
                "Brow",
                "Cheek",
                "Nose",
                "Tongue",
                "Head",
                "LeftEye",
                "RightEye",
                "LLF",
                "已处理",
            ],
        )
        self.moving = tk.BooleanVar()
        ttk.Checkbutton(row, text="只看有变化", variable=self.moving).pack(side="left")
        button(row, "读取模型输出", self.inspect_outputs)
        button(row, "返回实时", lambda: self.group.current(0))
        self.diagnostic = p
        self.gridview = ttk.Treeview(p, columns=("name", "input", "peak", "mapped", "sent"), show="headings")
        for key, title, w in zip(
            self.gridview["columns"],
            ("通道 / 输入 ID", "原始值", "短时峰值", "处理值", "成功注入"),
            (245, 110, 110, 110, 110),
        ):
            self.gridview.heading(key, text=title)
            self.gridview.column(key, width=w, minwidth=50)
        scroll = ttk.Scrollbar(p, command=self.gridview.yview)
        self.gridview.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.gridview.pack(fill="both", expand=True)

        p = self.scroll_page(book, "滤波")
        row = line(p)
        label(row, "头部与视线")
        self.algorithm = choice(row, ["指数平滑", "One Euro"])
        button(row, "低延迟预设", lambda: self.set_groups(FAST))
        button(row, "全部跟随原设置", lambda: self.set_groups({}))
        self.times = {}
        self.ema = []
        self.algorithm.bind("<<ComboboxSelected>>", lambda _: self.filter_state())
        for key, name in zip(FAST, GROUP_NAMES):
            row = line(p)
            ttk.Label(row, text=name, width=13).pack(side="left")
            value = tk.StringVar()
            self.times[key] = value
            box = ttk.Entry(row, textvariable=value, width=8)
            box.pack(side="left")
            if key in ("head", "gaze"):
                self.ema.append(box)
            label(row, " ms")
            button(row, "跟随", lambda v=value: v.set(""))
        row = line(p)
        self.freq = {}
        for key, name in zip(
            ("min_cutoff", "d_cutoff", "beta", "gaze_beta"), ("最低 Hz", "导数 Hz", "头部 β", "视线 β")
        ):
            label(row, name)
            var = self.freq[key] = tk.StringVar()
            ttk.Entry(row, textvariable=var, width=6).pack(side="left", padx=(0, 10))
        row = line(p)
        button(row, "应用滤波", self.apply_filter)
        label(row, " 留空跟随动作调节，0 为直通。One Euro 独立处理头部和视线。")

        p = self.scroll_page(book, "校准")
        row = line(p)
        label(row, "个人档案")
        self.person = choice(row, self.profiles.data["people"])
        self.person.bind("<<ComboboxSelected>>", lambda _: self.change_person(self.person.get()))
        button(row, "新建", self.new_person)
        button(row, "快速校准", self.calibrate)
        button(row, "清除当前方向校准", self.clear_calibration)
        ttk.Label(p, text="正对手机，先采集自然表情。按需逐项采集，每次保持动作 2 秒。最后确认保存。").pack(
            anchor="w", pady=12
        )
        row = line(p)
        for step in STEPS:
            button(row, step, lambda k=step: self.sample(k))
        self.progress = ttk.Progressbar(p, maximum=2)
        self.progress.pack(fill="x", pady=10)
        row = line(p)
        button(row, "确认保存校准", self.commit_calibration)
        button(row, "取消", self.cancel_calibration)
        self.cal_text = info(p)

        p = self.scroll_page(book, "模型与测试")
        row = line(p)
        self.output_mode = choice(row, MODES.values(), 21)
        button(row, "选择通道", self.select_channels)
        button(row, "应用输出", self.apply_channels)
        button(row, "刷新连接参数", self.refresh_inputs)
        self.selection = info(p)
        row = line(p)
        label(row, "测试动作")
        self.action = choice(row, ACTIONS)
        button(row, "仅本地预览", lambda: self.run_action(False))
        button(row, "发送到当前模型", lambda: self.run_action(True))
        button(row, "取消测试", self.engine.cancel_test)
        self.test_text = info(p)
        row = line(p)
        label(row, "绑定备注")
        self.bind_input = ttk.Combobox(row, width=20)
        self.bind_input.pack(side="left")
        label(row, " → ")
        self.bind_output = ttk.Combobox(row, width=20)
        self.bind_output.pack(side="left")
        button(row, "读取 ID", self.engine.inspect.set)
        button(row, "记录", self.note)
        self.bind_input.bind(
            "<<ComboboxSelected>>",
            lambda _: self.bind_output.set(self.settings.notes.get(self.bind_input.get(), "")),
        )
        ttk.Label(p, text="仅记录对应关系，实际绑定请在 VTS 完成。示例 MouthOpen → ParamMouthOpenY。").pack(
            anchor="w", pady=6
        )
        row = line(p)
        button(row, "导入档案", self.import_data)
        button(row, "导出模型档案", lambda: self.export(False))
        button(row, "含个人校准导出", lambda: self.export(True))
        row = line(p)
        label(row, "仅接收此手机 IPv4（空为不限）")
        self.ip = tk.StringVar()
        ip = ttk.Entry(row, textvariable=self.ip, width=18)
        ip.pack(side="left")
        self.connection_widgets.append(ip)
        button(row, "保存来源", lambda: self.save(True))
        self.sync()

    def sync(self):
        self.ready = False
        s = self.settings
        for k, (var, _) in self.tuning.items():
            var.set(getattr(s, k))
            self.tune(k)
        for k, var in self.switches.items():
            var.set(getattr(s, k))
        for k, (var, _, choices) in self.tracking_choices.items():
            var.set(choices[getattr(s, k)])
        self.orientation_var.set(self.orientations[s.phone_orientation])
        self.udp_var.set(str(s.udp_port))
        self.vts_var.set(str(s.vts_port))
        self.fps_var.set(str(s.fps))
        self.ip.set(s.source_ip)
        self.person.configure(values=list(self.profiles.data["people"]))
        self.person.set(self.profiles.data["activePerson"])
        self.algorithm.current(int(s.filter == "euro"))
        self.filter_state()
        self.set_groups(s.smoothing)
        for k, v in self.freq.items():
            v.set(str(getattr(s, k)))
        self.output_mode.set(MODES[s.mode])
        self.selected = list(s.channels)
        self.describe()
        self.ready = True

        if self.studio:
            self.studio.sync()

    def filter_state(self):
        for box in self.ema:
            box.configure(state="disabled" if self.algorithm.current() else "normal")

    def set_groups(self, groups):
        for k, var in self.times.items():
            var.set(str(groups.get(k, "")))

    def apply_patch_settings(self, **fields):
        try:
            updated = replace(self.read_settings(), **fields)
            updated.validate()
            self.settings = updated
            self.save(True)
        except (ValueError, TypeError) as e:
            messagebox.showerror("设置无效", str(e))

    def apply_filter(self):
        try:
            groups = {k: float(v.get()) for k, v in self.times.items() if v.get().strip()}
            self.apply_patch_settings(
                smoothing=groups,
                filter=("ema", "euro")[self.algorithm.current()],
                **{k: float(v.get()) for k, v in self.freq.items()},
            )
        except ValueError:
            messagebox.showerror("输入无效", "请输入数值")

    def describe(self):
        self.selection.set(
            f"已选 {len(self.selected)} 路 · 原始 52 路不滤波，Expr 为派生表情。应用后在 VTS 绑定输入。"
        )

    def select_channels(self):
        win = tk.Toplevel(self.root)
        win.title("勾选 VTS 自定义输入 · LLF 前缀")
        win.transient(self.root)
        win.grab_set()
        channels = CHANNELS + EXPRESSIONS
        box = tk.Listbox(
            win,
            selectmode="multiple",
            width=48,
            height=20,
            exportselection=False,
            bg="#202b37",
            fg="white",
            selectbackground="#287969",
            font=("Consolas", 11),
        )

        def choose(keys):
            box.selection_clear(0, "end")
            for i, k in enumerate(channels):
                if k in keys:
                    box.selection_set(i)

        row = line(win)
        button(row, "52 路", lambda: choose(CHANNELS))
        button(row, "全部", lambda: choose(channels))
        button(row, "清空", lambda: choose([]))

        def done():
            self.selected = [channels[i] for i in box.curselection()]
            self.describe()
            win.destroy()

        button(row, "选好", done)
        for k in channels:
            box.insert("end", "LLF" + k)
        choose(self.selected)
        bar = ttk.Scrollbar(win, command=box.yview)
        box.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)

    def apply_channels(self):
        mode = list(MODES)[self.output_mode.current()]
        if mode != "compat" and self.selected:
            names = ", ".join("LLF" + k for k in self.selected)
            if not messagebox.askokcancel(
                "确认输出", f"将在连接时补建缺失输入，共选择 {len(self.selected)} 项。\n{names}"
            ):
                return
        self.apply_patch_settings(mode=mode, channels=tuple(self.selected))

    def refresh_inputs(self):
        with self.engine.lock:
            self.engine.registry_version += 1
            self.engine.refresh.set()

    def inspect_outputs(self):
        self.engine.inspect.set()
        self.group.set("模型输出")

    def note(self):
        k, v = self.bind_input.get().strip(), self.bind_output.get().strip()
        if not k:
            return
        notes = self.settings.notes.copy()
        if v:
            notes[k] = v
        else:
            notes.pop(k, None)
        self.apply_patch_settings(notes=notes)

    def change_person(self, name):
        if not self.save(True):
            return
        d = self.profiles.data
        d["people"].setdefault(name, {})
        d["activePerson"] = name
        self.load_current()

    def new_person(self):
        name = simpledialog.askstring("新建个人档案", "名称（1–64 个字符）")
        if name and 0 < len(name.strip()) <= 64:
            self.change_person(name.strip())

    def load_current(self):
        self.cancel_calibration()
        self.settings = self.profiles.settings(self.demo_var.get())
        self.sync()
        self.engine.update_settings(self.settings)
        with self.engine.lock:
            self.engine.invalidate()
        self.save()

    def export(self, personal):
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON", "*.json")])
        if path and self.save(True):
            try:
                self.profiles.save(Path(path), personal)
            except (OSError, ValueError) as e:
                messagebox.showerror("导出失败", str(e))

    def import_data(self):
        if self.engine.running or self.engine.player:
            return messagebox.showinfo("导入", "请先停止连接和关闭片段")
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if path:
            try:
                d = Profiles.read(Path(path))
                if self.profiles.blocked:
                    raise ValueError(self.profiles.blocked)
                from body import channels
                from curves import merge

                lines = []
                for mid, patch in d["models"].items():
                    m = merge(d["defaultProfile"], patch)
                    n = (
                        len(m.get("channels", [])) + len(channels(m.get("body", {})))
                        if m.get("mode", "compat") != "compat"
                        else 0
                    )
                    targets = sum(r["action"]["kind"] != "preview" for r in m.get("rules", []))
                    lines.append(f"{mid} · 候选 {n} · 待核验绑定 {targets}")
                for mid in self.profiles.data["models"].keys() - d["models"].keys():
                    lines.append(mid + " · 移除")
                if messagebox.askokcancel(
                    "导入", "替换模型和全局设置，所有动作回预演。继续？\n" + "\n".join(lines)
                ):
                    if d["people"] == {"默认": {}}:
                        for key in ("people", "activePerson"):
                            d[key] = self.profiles.data[key]
                    self.profiles.data = d
                    self.load_current()
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as e:
                messagebox.showerror("导入失败", str(e))

    def sample(self, step):
        e = self.engine
        if self.pending_step:
            return
        with e.lock:
            if (
                self.settings.demo
                or e.recording
                or e.player
                or not e.running
                or not e.latest
                or time.monotonic() - e.latest[1] > 1
                or e.test
            ):
                self.cal_text.set("请先接入真实手机数据，并结束动作测试")
                return
            e.actions.reset()
            self.pending_step = step
            self.epoch = e.source_epoch
            e.sampling = (time.monotonic() + 2, [])
        self.cal_text.set("保持动作 · " + step)

    def cancel_calibration(self):
        with self.engine.lock:
            self.engine.sampling = None
        self.recommended = None
        self.pending_step = self.draft = None
        self.progress["value"] = 0
        self.cal_text.set("")

    def commit_calibration(self):
        if self.draft and not self.pending_step:
            if self.epoch != self.engine.source_epoch:
                self.cancel_calibration()
                return
            patch = subset(self.draft, PERSON)
            if getattr(self, "recommended", None) and messagebox.askyesno(
                "嘴部校准",
                f"采用本次 P95 建议门限 {self.recommended['close']:.3f} / {self.recommended['open']:.3f}？",
            ):
                patch["mouthGate"] = self.recommended
            self.apply_patch_settings(**patch)
            self.cancel_calibration()
            self.cal_text.set("已应用校准")

    def calibration_tick(self, now):
        e = self.engine
        if (self.pending_step or self.draft) and (e.source_epoch != self.epoch or not e.running):
            self.cancel_calibration()
            self.cal_text.set("来源变化，校准已取消")
        if not self.pending_step:
            return
        with e.lock:
            if not e.sampling:
                self.cancel_calibration()
                return
            end, frames = e.sampling
            self.progress["value"] = 2 + now - end
            if now < end:
                return
            e.sampling = None
        step, self.pending_step = self.pending_step, None
        try:
            self.draft = calibrate_step(self.draft or self.settings, step, frames)
            if step == "自然表情" and self.settings.mouthGate.get("enabled"):
                from mapping import Mapper, clamp

                q = sorted(Mapper().map(f, replace(self.draft, mouthGate={}), 0)["MouthOpen"] for f in frames)
                close = round(clamp(q[int(0.95 * (len(q) - 1))] + 0.01, 0.01, 0.12), 3)
                self.recommended = dict(enabled=True, close=close, open=max(close + 0.02, 0.08))
            peaks = "  ".join(f"{k} {v:.2f}" for k, v in self.draft.peak.items())
            self.cal_text.set(f"{step} · 已采集 {len(frames)} 帧，待确认。可继续下一项。\n{peaks}")
        except ValueError as exc:
            self.cal_text.set(str(exc))

    def run_action(self, send):
        e = self.engine
        targets = ACTIONS[self.action.get()]
        if send and (not e.state.connected or not e.state.model_id or not targets.keys() & e.ranges.keys()):
            return messagebox.showinfo("动作测试", "请载入模型并启用相应输入。嘟嘴需要扩展通道。")
        with e.lock:
            if e.recording or e.player or self.draft:
                return messagebox.showinfo("动作测试", "请先结束录制、回放或校准")
            targets = {
                k: (e.state.values.get(k, x), y) if k.startswith("FaceAngle") else (x, y)
                for k, (x, y) in ACTIONS[self.action.get()].items()
            }
            e.actions.reset()
            if self.pending_step:
                return
            if send:
                targets = {k: v for k, v in targets.items() if k in e.ranges}
                if not e.state.connected or not e.state.model_id or not targets:
                    return
                if not e.stamp or time.monotonic() - e.stamp > 1:
                    e.held_values = {}
                    e.state.values = {}
            e.test = (time.monotonic(), targets, send)

    def panel_tick(self, state):
        e = self.engine
        now = time.monotonic()
        if e.model_pending and not self.stopping:
            if self.save_job:
                self.save()
            self.profiles.model = state.model_id
            self.last_raw.clear()
            self.activity.clear()
            self.bind_input.set("")
            self.bind_output.set("")
            self.load_current()
            with e.lock:
                if e.state.model_id == state.model_id:
                    e.model_pending = False
        self.live_model.set(f"模型 · {state.model}     {e.summary}     个人 · {self.person.get()}")
        self.calibration_tick(now)
        test = e.test
        if test:
            start, targets, send = test
            t = now - start
            if t >= 1:
                e.cancel_test()
                self.test_text.set("测试结束")
            else:
                a = min(1, t * 5, (1 - t) * 5)
                values = "   ".join(f"{k} {x + (y - x) * a:.2f}" for k, (x, y) in targets.items())
                self.test_text.set(("发送" if send else "本地预览") + f" · 剩余 {1 - t:.1f}s   " + values)
        else:
            self.test_text.set("仅本地预览不会发送测试值。测试时保持其他通道的实时输入。")
        if getattr(self, "seen_outputs", None) is not e.outputs:
            self.seen_outputs = e.outputs
            self.bind_output.configure(values=[x["name"] for x in e.outputs])
        if getattr(self, "seen_ranges", None) is not e.ranges:
            self.seen_ranges = e.ranges
            self.bind_input.configure(values=sorted(e.ranges))
        if not self.diagnostic.winfo_ismapped():
            return
        total, recent, _one, rtt, age = e.stats.report(now)
        counts = "  ".join(f"{k} {recent[k]}/{v}" for k, v in total.items())

        def elapsed(t):
            return f"{now - t:.1f}s" if t else "—"

        self.stats_text.set(
            f"最近报文 {elapsed(state.last_packet)}  有效帧 {elapsed(state.last_received)}  注入 {elapsed(e.sent_time)}  "
            f"RTT / 帧龄 (P50/P95 ms)   {rtt} · {age}\n近 10 秒 / 累计    {counts}"
        )
        group = self.group.get()
        rows = []
        if group == "模型输出":
            rows = [(p["name"], p["value"], p["min"], p["max"], p["defaultValue"]) for p in e.outputs]
            titles = ("模型 ID", "当前值", "最小", "最大", "默认")
        else:
            titles = ("通道 / 输入 ID", "原始值", "短时峰值", "处理值", "成功注入")
            for k in dict.fromkeys([*BLENDSHAPES, *state.values]):
                if group == "已处理" and k not in state.values:
                    continue
                if group not in ("全部", "已处理") and not k.startswith(group):
                    continue
                raw = state.raw.get(k)
                value = state.values.get(k)
                x = raw if raw is not None else value
                if x is not None and abs(x - self.last_raw.get(k, 0)) > 0.005:
                    self.activity[k] = now
                    self.last_raw[k] = x
                if self.moving.get() and now - self.activity.get(k, -1) > 0.7:
                    continue
                peak, t = e.peaks.get(k, (None, 0))
                rows.append((k, raw, peak if now - t < 0.7 else None, value, e.last_sent.get(k)))
        tree = self.gridview
        for k, title in zip(tree["columns"], titles):
            tree.heading(k, text=title)
        current = set(tree.get_children())
        for i, (name, *data) in enumerate(rows):
            iid = str(i)
            vals = (name, *("—" if x is None else f"{x:.3f}" for x in data))
            if iid in current:
                tree.item(iid, values=vals)
                current.remove(iid)
            else:
                tree.insert("", "end", iid=iid, values=vals)
        if current:
            tree.delete(*current)
