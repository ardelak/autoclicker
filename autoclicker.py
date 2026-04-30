import json
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import pyautogui
import keyboard
from pynput import mouse as pmouse, keyboard as pkbd
from pynput.keyboard import Controller as KbdController

PRESETS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets.json")

DCLICK_WINDOW = 0.30
DCLICK_DISTANCE = 5

# Keys we never record — they control the app itself
CONTROL_KEYS = {pkbd.Key.f6, pkbd.Key.f7, pkbd.Key.f8, pkbd.Key.f9}

# Pure modifier keys — ignored on their own; their effect comes through in key.char
MODIFIER_KEYS = {
    pkbd.Key.shift, pkbd.Key.shift_l, pkbd.Key.shift_r,
    pkbd.Key.ctrl, pkbd.Key.ctrl_l, pkbd.Key.ctrl_r,
    pkbd.Key.alt, pkbd.Key.alt_l, pkbd.Key.alt_r,
    pkbd.Key.cmd, pkbd.Key.cmd_l, pkbd.Key.cmd_r,
    pkbd.Key.alt_gr,
}


# ── Recorder ──────────────────────────────────────────────────────────────────

class Recorder:
    """
    Captures real mouse clicks AND key presses globally via pynput while the
    main window is hidden, so the user can interact normally. After stopping,
    raw events are merged into a clean action timeline:
      - consecutive same-spot clicks → double_click
      - consecutive printable keys   → type "..."
      - special keys (Enter/Tab/...) → key
    """

    def __init__(self, on_count=None):
        self.raw = []
        self.lock = threading.Lock()
        self.start_time = 0.0
        self.mouse_listener = None
        self.key_listener = None
        self.on_count = on_count

    def start(self):
        self.raw = []
        self.start_time = time.time()
        self.mouse_listener = pmouse.Listener(on_click=self._on_click)
        self.key_listener = pkbd.Listener(on_press=self._on_key)
        self.mouse_listener.start()
        self.key_listener.start()

    def stop(self):
        for listener in (self.mouse_listener, self.key_listener):
            if listener:
                try:
                    listener.stop()
                except Exception:
                    pass
        self.mouse_listener = None
        self.key_listener = None
        return self._finalize()

    def _push(self, event):
        with self.lock:
            self.raw.append(event)
            n = len(self.raw)
        if self.on_count:
            self.on_count(n)

    # ── input handlers ────────────────────────────────────────────────────────

    def _on_click(self, x, y, button, pressed):
        if not pressed or button != pmouse.Button.left:
            return
        self._push({"kind": "click", "x": x, "y": y, "t": time.time()})

    def _on_key(self, key):
        if key in CONTROL_KEYS or key in MODIFIER_KEYS:
            return

        # Treat space as a typed character so it joins surrounding text
        if key == pkbd.Key.space:
            self._push({"kind": "char", "char": " ", "t": time.time()})
            return

        char = getattr(key, "char", None)
        if char is not None and char.isprintable() and len(char) == 1:
            self._push({"kind": "char", "char": char, "t": time.time()})
            return

        # Special key — store its pyautogui-compatible name
        name = getattr(key, "name", None) or str(key).replace("Key.", "")
        self._push({"kind": "special", "name": name, "t": time.time()})

    # ── post-processing ───────────────────────────────────────────────────────

    def _finalize(self):
        with self.lock:
            events = sorted(self.raw, key=lambda e: e["t"])

        # Pass 1 — merge double-clicks
        merged = []
        i = 0
        while i < len(events):
            cur = events[i]
            nxt = events[i + 1] if i + 1 < len(events) else None
            if (cur["kind"] == "click" and nxt and nxt["kind"] == "click"
                and (nxt["t"] - cur["t"]) <= DCLICK_WINDOW
                and abs(nxt["x"] - cur["x"]) <= DCLICK_DISTANCE
                and abs(nxt["y"] - cur["y"]) <= DCLICK_DISTANCE):
                merged.append({"kind": "double_click", "x": cur["x"], "y": cur["y"], "t": cur["t"]})
                i += 2
            else:
                merged.append(cur)
                i += 1

        # Pass 2 — batch consecutive printable chars into "type" actions
        batched = []
        for ev in merged:
            if ev["kind"] == "char" and batched and batched[-1].get("kind") == "type":
                batched[-1]["text"] += ev["char"]
                # keep the original start time — preserves overall timing
            elif ev["kind"] == "char":
                batched.append({"kind": "type", "text": ev["char"], "t": ev["t"]})
            else:
                batched.append(ev)

        # Pass 3 — convert absolute timestamps into per-action delays
        actions = []
        last_t = self.start_time
        for ev in batched:
            action = {"delay": round(ev["t"] - last_t, 3)}
            if ev["kind"] == "click":
                action.update(type="click", x=ev["x"], y=ev["y"])
            elif ev["kind"] == "double_click":
                action.update(type="double_click", x=ev["x"], y=ev["y"])
            elif ev["kind"] == "type":
                action.update(type="type", text=ev["text"])
            elif ev["kind"] == "special":
                action.update(type="key", key=ev["name"])
            actions.append(action)
            last_t = ev["t"]
        return actions


# ── Main application ──────────────────────────────────────────────────────────

class AutoClickerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Multi Location Auto Clicker")
        self.root.geometry("620x740")
        self.root.resizable(False, False)
        self.root.configure(bg="#1a1a2e")

        self.actions = []
        self.is_playing = False
        self.is_recording = False
        self.play_thread = None
        self.recorder = None
        self.kb_controller = KbdController()
        self.rec_indicator = None
        self.rec_indicator_var = None
        self.presets = self._load_presets_file()

        self.setup_ui()
        self.setup_hotkeys()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── Preset persistence ────────────────────────────────────────────────────

    def _load_presets_file(self):
        if not os.path.exists(PRESETS_FILE):
            return {}
        try:
            with open(PRESETS_FILE, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_presets_file(self):
        with open(PRESETS_FILE, "w") as f:
            json.dump(self.presets, f, indent=2)

    # ── UI ────────────────────────────────────────────────────────────────────

    def setup_ui(self):
        title_frame = tk.Frame(self.root, bg="#16213e", pady=14)
        title_frame.pack(fill=tk.X)
        tk.Label(title_frame, text="Multi Location Auto Clicker",
                 fg="#e94560", bg="#16213e", font=("Arial", 16, "bold")).pack()
        tk.Label(title_frame, text="Record clicks, double-clicks, and typing — then play it back",
                 fg="#a8a8b3", bg="#16213e", font=("Arial", 9)).pack()

        self.status_var = tk.StringVar(value="Ready — press F6 to start recording")
        status_frame = tk.Frame(self.root, bg="#0f3460", pady=6)
        status_frame.pack(fill=tk.X)
        tk.Label(status_frame, textvariable=self.status_var,
                 bg="#0f3460", fg="#e2e2e2", font=("Arial", 9)).pack(padx=10)

        # Actions list
        list_frame = tk.LabelFrame(self.root, text=" Recorded Actions ",
                                    fg="#e94560", bg="#1a1a2e",
                                    font=("Arial", 10, "bold"),
                                    padx=8, pady=8)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)

        header = tk.Frame(list_frame, bg="#16213e")
        header.pack(fill=tk.X, pady=(0, 3))
        tk.Label(header,
                 text="   #   Action      Detail                        Delay",
                 bg="#16213e", fg="#a8a8b3", font=("Courier", 10)).pack(side=tk.LEFT, padx=5)

        list_container = tk.Frame(list_frame, bg="#1a1a2e")
        list_container.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(list_container)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.action_listbox = tk.Listbox(
            list_container,
            yscrollcommand=scrollbar.set,
            font=("Courier", 10), height=9,
            bg="#16213e", fg="#e2e2e2",
            selectbackground="#e94560", selectforeground="white",
            borderwidth=0, highlightthickness=0,
        )
        self.action_listbox.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)
        scrollbar.config(command=self.action_listbox.yview)

        list_btn_frame = tk.Frame(list_frame, bg="#1a1a2e", pady=5)
        list_btn_frame.pack(fill=tk.X)

        tk.Button(list_btn_frame, text="Remove Selected", command=self.remove_selected,
                  bg="#e74c3c", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(list_btn_frame, text="Clear All", command=self.clear_all,
                  bg="#c0392b", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT)

        self.action_count_var = tk.StringVar(value="0 actions")
        tk.Label(list_btn_frame, textvariable=self.action_count_var,
                 bg="#1a1a2e", fg="#a8a8b3", font=("Arial", 9)).pack(side=tk.RIGHT, padx=5)

        # Delay adjustment row
        delay_row = tk.Frame(list_frame, bg="#1a1a2e", pady=2)
        delay_row.pack(fill=tk.X)

        tk.Button(delay_row, text="Reset Delays → 1s", command=self.reset_delays_to_1s,
                  bg="#8e44ad", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 8))

        tk.Label(delay_row, text="Set all to:",
                 bg="#1a1a2e", fg="#e2e2e2", font=("Arial", 9)).pack(side=tk.LEFT)
        self.bulk_delay_var = tk.StringVar(value="1.0")
        tk.Entry(delay_row, textvariable=self.bulk_delay_var, width=6,
                 bg="#16213e", fg="#e2e2e2", insertbackground="white",
                 relief=tk.FLAT, font=("Arial", 9)).pack(side=tk.LEFT, padx=4)
        tk.Label(delay_row, text="s", bg="#1a1a2e", fg="#a8a8b3",
                 font=("Arial", 9)).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(delay_row, text="Apply", command=self.apply_bulk_delay,
                  bg="#2980b9", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=8, pady=2, cursor="hand2").pack(side=tk.LEFT, padx=(0, 8))

        tk.Label(delay_row, text="Adjust:",
                 bg="#1a1a2e", fg="#e2e2e2", font=("Arial", 9)).pack(side=tk.LEFT)
        tk.Button(delay_row, text="−0.1s", command=lambda: self.adjust_delays(-0.1),
                  bg="#34495e", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=6, pady=2, cursor="hand2").pack(side=tk.LEFT, padx=2)
        tk.Button(delay_row, text="+0.1s", command=lambda: self.adjust_delays(+0.1),
                  bg="#34495e", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=6, pady=2, cursor="hand2").pack(side=tk.LEFT, padx=2)

        # Settings
        settings_frame = tk.LabelFrame(self.root, text=" Playback Settings ",
                                        fg="#e94560", bg="#1a1a2e",
                                        font=("Arial", 10, "bold"),
                                        padx=10, pady=8)
        settings_frame.pack(fill=tk.X, padx=10, pady=4)

        tk.Label(settings_frame, text="Speed (1.0 = recorded):",
                 bg="#1a1a2e", fg="#e2e2e2", font=("Arial", 10)).grid(row=0, column=0, sticky=tk.W, pady=3)
        self.speed_var = tk.StringVar(value="1.0")
        tk.Entry(settings_frame, textvariable=self.speed_var, width=10,
                 bg="#16213e", fg="#e2e2e2", insertbackground="white",
                 relief=tk.FLAT, font=("Arial", 10)).grid(row=0, column=1, sticky=tk.W, padx=10)

        tk.Label(settings_frame, text="Repeat Count (0=∞):",
                 bg="#1a1a2e", fg="#e2e2e2", font=("Arial", 10)).grid(row=1, column=0, sticky=tk.W, pady=3)
        self.repeat_var = tk.StringVar(value="1")
        tk.Entry(settings_frame, textvariable=self.repeat_var, width=10,
                 bg="#16213e", fg="#e2e2e2", insertbackground="white",
                 relief=tk.FLAT, font=("Arial", 10)).grid(row=1, column=1, sticky=tk.W, padx=10)

        # Presets
        preset_frame = tk.LabelFrame(self.root, text=" Presets ",
                                      fg="#e94560", bg="#1a1a2e",
                                      font=("Arial", 10, "bold"),
                                      padx=10, pady=8)
        preset_frame.pack(fill=tk.X, padx=10, pady=4)

        self.preset_var = tk.StringVar()
        self.preset_combo = ttk.Combobox(
            preset_frame, textvariable=self.preset_var,
            state="readonly", font=("Arial", 10), width=26,
        )
        self.preset_combo.pack(side=tk.LEFT, padx=(0, 6))
        self._refresh_preset_list()

        tk.Button(preset_frame, text="Save", command=self.save_preset,
                  bg="#2980b9", fg="white", font=("Arial", 9, "bold"),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(preset_frame, text="Load", command=self.load_preset,
                  bg="#27ae60", fg="white", font=("Arial", 9, "bold"),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(preset_frame, text="Delete", command=self.delete_preset,
                  bg="#7f8c8d", fg="white", font=("Arial", 9, "bold"),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT)

        # Control buttons
        ctrl_frame = tk.Frame(self.root, bg="#1a1a2e", pady=8)
        ctrl_frame.pack(fill=tk.X, padx=10)

        self.record_btn = tk.Button(
            ctrl_frame, text="● Record  F6", command=self.toggle_recording,
            bg="#c0392b", fg="white", font=("Arial", 10, "bold"),
            relief=tk.FLAT, padx=12, pady=8, cursor="hand2", width=14,
        )
        self.record_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.play_btn = tk.Button(
            ctrl_frame, text="▶ Play  F7", command=self.start_playback,
            bg="#27ae60", fg="white", font=("Arial", 10, "bold"),
            relief=tk.FLAT, padx=12, pady=8, cursor="hand2", width=12,
        )
        self.play_btn.pack(side=tk.LEFT, padx=4)

        self.stop_btn = tk.Button(
            ctrl_frame, text="■ Stop  F8", command=self.stop_all,
            bg="#7f8c8d", fg="white", font=("Arial", 10, "bold"),
            relief=tk.FLAT, padx=12, pady=8, cursor="hand2", width=12,
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=4)

        # Shortcuts reference
        sc_frame = tk.LabelFrame(self.root, text=" Keyboard Shortcuts ",
                                  fg="#e94560", bg="#1a1a2e",
                                  font=("Arial", 10, "bold"),
                                  padx=10, pady=6)
        sc_frame.pack(fill=tk.X, padx=10, pady=5)

        for key, desc in [
            ("F6",  "Start / stop recording (clicks, double-clicks, typing)"),
            ("F7",  "Play back the recorded sequence"),
            ("F8",  "Stop playback or recording"),
            ("F9",  "Panic stop — abort everything"),
        ]:
            row = tk.Frame(sc_frame, bg="#1a1a2e")
            row.pack(fill=tk.X, pady=1)
            tk.Label(row, text=key, font=("Courier", 9, "bold"),
                     bg="#0f3460", fg="#e94560", width=5,
                     padx=3, pady=2).pack(side=tk.LEFT, padx=(0, 8))
            tk.Label(row, text=desc, font=("Arial", 9),
                     bg="#1a1a2e", fg="#a8a8b3").pack(side=tk.LEFT)

    # ── Hotkeys ───────────────────────────────────────────────────────────────

    def setup_hotkeys(self):
        keyboard.add_hotkey("f6", self.toggle_recording)
        keyboard.add_hotkey("f7", self.start_playback)
        keyboard.add_hotkey("f8", self.stop_all)
        keyboard.add_hotkey("f9", self.stop_all)

    # ── Recording ─────────────────────────────────────────────────────────────

    def toggle_recording(self):
        if self.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self):
        if self.is_playing or self.is_recording:
            return
        self.is_recording = True
        self.actions = []
        self._refresh_listbox()
        self.action_count_var.set("0 actions")
        self.status_var.set("Recording... press F6 or F8 to stop")
        self.record_btn.config(text="■ Stop Rec  F6", bg="#16213e")
        self.stop_btn.config(state=tk.NORMAL, bg="#e74c3c")

        self.root.iconify()
        self.root.after(150, self._show_rec_indicator)

        self.recorder = Recorder(on_count=self._on_record_count)
        self.root.after(120, self.recorder.start)

    def _on_record_count(self, n):
        if self.rec_indicator_var:
            self.root.after(0, lambda: self.rec_indicator_var.set(f"● REC   {n} event{'s' if n != 1 else ''}"))

    def stop_recording(self):
        if not self.is_recording:
            return
        self.is_recording = False
        actions = self.recorder.stop() if self.recorder else []
        self.recorder = None
        self.actions = actions
        self._hide_rec_indicator()
        self.root.deiconify()
        self.root.lift()
        self._refresh_listbox()
        n = len(self.actions)
        self.action_count_var.set(f"{n} action{'s' if n != 1 else ''}")
        self.record_btn.config(text="● Record  F6", bg="#c0392b")
        self.stop_btn.config(state=tk.DISABLED, bg="#7f8c8d")
        self.status_var.set(
            f"Recorded {n} action{'s' if n != 1 else ''} — press F7 to play back"
            if n else "Nothing recorded — press F6 to try again"
        )

    def _show_rec_indicator(self):
        self.rec_indicator = tk.Toplevel(self.root)
        self.rec_indicator.attributes("-topmost", True)
        self.rec_indicator.overrideredirect(True)
        self.rec_indicator.geometry("+30+30")
        self.rec_indicator.configure(bg="#000000")
        self.rec_indicator_var = tk.StringVar(value="● REC   0 events")
        tk.Label(self.rec_indicator, textvariable=self.rec_indicator_var,
                 bg="#000000", fg="#ff3344",
                 font=("Arial", 13, "bold"),
                 padx=14, pady=6).pack()

    def _hide_rec_indicator(self):
        if self.rec_indicator:
            try:
                self.rec_indicator.destroy()
            except tk.TclError:
                pass
            self.rec_indicator = None
            self.rec_indicator_var = None

    # ── Preset actions ────────────────────────────────────────────────────────

    def _refresh_preset_list(self):
        names = sorted(self.presets.keys())
        self.preset_combo["values"] = names
        if names and self.preset_var.get() not in names:
            self.preset_var.set(names[0])

    def save_preset(self):
        name = simpledialog.askstring(
            "Save Preset", "Enter a name for this preset:",
            initialvalue=self.preset_var.get() or "",
            parent=self.root,
        )
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.presets and not messagebox.askyesno(
            "Overwrite?", f'Preset "{name}" already exists. Overwrite?', parent=self.root
        ):
            return
        self.presets[name] = {
            "actions": list(self.actions),
            "speed": self.speed_var.get(),
            "repeat": self.repeat_var.get(),
        }
        self._save_presets_file()
        self._refresh_preset_list()
        self.preset_var.set(name)
        self.status_var.set(f'Preset "{name}" saved ({len(self.actions)} actions)')

    def load_preset(self):
        name = self.preset_var.get()
        if not name or name not in self.presets:
            messagebox.showinfo("No Preset", "Select a preset from the dropdown first.", parent=self.root)
            return
        data = self.presets[name]

        if "actions" in data:
            self.actions = [dict(a) for a in data["actions"]]
        elif "coordinates" in data:   # legacy
            delay_s = float(data.get("delay", 500)) / 1000.0
            self.actions = [
                {"type": "click", "x": int(c[0]), "y": int(c[1]), "delay": delay_s}
                for c in data["coordinates"]
            ]
        else:
            self.actions = []

        self.speed_var.set(data.get("speed", "1.0"))
        self.repeat_var.set(data.get("repeat", "1"))
        self._refresh_listbox()
        n = len(self.actions)
        self.action_count_var.set(f"{n} action{'s' if n != 1 else ''}")
        self.status_var.set(f'Loaded "{name}" — {n} action{"s" if n != 1 else ""}')

    def delete_preset(self):
        name = self.preset_var.get()
        if not name or name not in self.presets:
            messagebox.showinfo("No Preset", "Select a preset from the dropdown first.", parent=self.root)
            return
        if not messagebox.askyesno("Delete Preset", f'Delete preset "{name}"?', parent=self.root):
            return
        del self.presets[name]
        self._save_presets_file()
        self._refresh_preset_list()
        self.status_var.set(f'Preset "{name}" deleted')

    # ── List helpers ──────────────────────────────────────────────────────────

    def _format_action(self, i, a):
        t = a["type"]
        if t == "click":
            detail = f"({a['x']}, {a['y']})"
            label = "Click"
        elif t == "double_click":
            detail = f"({a['x']}, {a['y']})"
            label = "DblClick"
        elif t == "type":
            text = a["text"]
            if len(text) > 26:
                text = text[:23] + "..."
            detail = f'"{text}"'
            label = "Type"
        elif t == "key":
            detail = a["key"]
            label = "Key"
        else:
            detail = str(a)
            label = "?"
        return f"  {i:>3}.  {label:<9} {detail:<28} +{a.get('delay', 0):.2f}s"

    def _refresh_listbox(self):
        self.action_listbox.delete(0, tk.END)
        for i, a in enumerate(self.actions, 1):
            self.action_listbox.insert(tk.END, self._format_action(i, a))

    def remove_selected(self):
        sel = self.action_listbox.curselection()
        if not sel:
            messagebox.showinfo("No Selection", "Click an action in the list first.")
            return
        idx = sel[0]
        self.actions.pop(idx)
        self._refresh_listbox()
        n = len(self.actions)
        self.action_count_var.set(f"{n} action{'s' if n != 1 else ''}")
        self.status_var.set(f"Removed. {n} remaining.")

    def clear_all(self):
        if not self.actions:
            return
        if messagebox.askyesno("Clear All", "Remove all recorded actions?"):
            self.actions.clear()
            self._refresh_listbox()
            self.action_count_var.set("0 actions")
            self.status_var.set("All actions cleared")

    def reset_delays_to_1s(self):
        if not self.actions:
            return
        for a in self.actions:
            a["delay"] = 1.0
        self._refresh_listbox()
        self.status_var.set(f"All {len(self.actions)} delays reset to 1.0s")

    def apply_bulk_delay(self):
        if not self.actions:
            return
        try:
            value = max(0.0, float(self.bulk_delay_var.get()))
        except ValueError:
            messagebox.showerror("Invalid Input", "Delay must be a number.")
            return
        for a in self.actions:
            a["delay"] = value
        self._refresh_listbox()
        self.status_var.set(f"All {len(self.actions)} delays set to {value:.2f}s")

    def adjust_delays(self, delta):
        if not self.actions:
            return
        for a in self.actions:
            a["delay"] = max(0.0, round(a.get("delay", 0) + delta, 3))
        self._refresh_listbox()
        sign = "+" if delta >= 0 else ""
        self.status_var.set(f"Adjusted all delays by {sign}{delta:.2f}s")

    # ── Playback ──────────────────────────────────────────────────────────────

    def start_playback(self):
        if self.is_recording:
            return
        if not self.actions:
            messagebox.showwarning("No Actions", "Record or load a sequence first.")
            return
        if self.is_playing:
            return
        try:
            speed = max(0.05, float(self.speed_var.get()))
            repeat = int(self.repeat_var.get())
        except ValueError:
            messagebox.showerror("Invalid Input", "Speed must be a number, repeat must be an integer.")
            return

        self.is_playing = True
        self.play_btn.config(state=tk.DISABLED)
        self.record_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL, bg="#e74c3c")
        self.status_var.set("Playing back — press F8 or F9 to stop")

        self.play_thread = threading.Thread(
            target=self._play_loop, args=(speed, repeat), daemon=True
        )
        self.play_thread.start()

    def _interruptible_sleep(self, seconds):
        end = time.time() + seconds
        while self.is_playing and time.time() < end:
            time.sleep(min(0.05, end - time.time()))

    def _execute(self, action):
        t = action["type"]
        if t == "click":
            pyautogui.click(action["x"], action["y"])
        elif t == "double_click":
            pyautogui.doubleClick(action["x"], action["y"])
        elif t == "type":
            # pynput.Controller.type handles Unicode (Cyrillic, accents, CJK, emoji)
            # while pyautogui.typewrite is ASCII-only. 20ms per char prevents drops.
            for ch in action["text"]:
                if not self.is_playing:
                    return
                try:
                    self.kb_controller.type(ch)
                except Exception:
                    pass
                time.sleep(0.02)
        elif t == "key":
            try:
                pyautogui.press(action["key"])
            except Exception:
                pass

    def _play_loop(self, speed, repeat):
        iteration = 0
        while self.is_playing:
            for action in self.actions:
                if not self.is_playing:
                    break
                wait = action.get("delay", 0) / speed
                if wait > 0:
                    self._interruptible_sleep(wait)
                if not self.is_playing:
                    break
                self._execute(action)
                self.root.after(0, lambda i=iteration + 1:
                                self.status_var.set(f"Playing — round {i}"))
            iteration += 1
            if repeat > 0 and iteration >= repeat:
                break
        self.root.after(0, self._on_play_stopped)

    def _on_play_stopped(self):
        self.is_playing = False
        self.play_btn.config(state=tk.NORMAL)
        self.record_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED, bg="#7f8c8d")
        self.status_var.set("Stopped — press F7 to replay or F6 to record again")

    # ── Stop / cleanup ────────────────────────────────────────────────────────

    def stop_all(self):
        if self.is_recording:
            self.stop_recording()
        if self.is_playing:
            self.is_playing = False

    def on_close(self):
        self.is_playing = False
        if self.recorder:
            try:
                self.recorder.stop()
            except Exception:
                pass
        self._hide_rec_indicator()
        keyboard.unhook_all()
        self.root.destroy()


def main():
    pyautogui.FAILSAFE = True
    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
