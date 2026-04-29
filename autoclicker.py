import json
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import pyautogui
import keyboard
from pynput import mouse as pmouse

PRESETS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets.json")

DCLICK_WINDOW = 0.30      # seconds — two clicks within this become a double-click
DCLICK_DISTANCE = 5       # pixels  — and within this distance


# ── Recorder ──────────────────────────────────────────────────────────────────

class Recorder:
    """
    Records real mouse clicks globally via pynput while the main window is hidden,
    so the user can interact normally with other apps. After stopping, raw clicks
    are post-processed to merge consecutive same-spot clicks into double-clicks
    and converted to (delay-since-previous-event, x, y, type) tuples.
    """

    def __init__(self, on_count=None):
        self.raw = []
        self.start_time = 0.0
        self.listener = None
        self.on_count = on_count   # callback(int) fired on each captured click

    def start(self):
        self.raw = []
        self.start_time = time.time()
        self.listener = pmouse.Listener(on_click=self._on_click)
        self.listener.start()

    def stop(self):
        if self.listener:
            self.listener.stop()
            self.listener = None
        return self._finalize()

    def _on_click(self, x, y, button, pressed):
        if not pressed or button != pmouse.Button.left:
            return
        self.raw.append({"x": x, "y": y, "t": time.time()})
        if self.on_count:
            self.on_count(len(self.raw))

    def _finalize(self):
        # Merge close-together same-spot clicks into double-clicks
        merged = []
        i = 0
        while i < len(self.raw):
            cur = self.raw[i]
            nxt = self.raw[i + 1] if i + 1 < len(self.raw) else None
            if (nxt
                and (nxt["t"] - cur["t"]) <= DCLICK_WINDOW
                and abs(nxt["x"] - cur["x"]) <= DCLICK_DISTANCE
                and abs(nxt["y"] - cur["y"]) <= DCLICK_DISTANCE):
                merged.append({"type": "double_click", "x": cur["x"], "y": cur["y"], "t": cur["t"]})
                i += 2
            else:
                merged.append({"type": "click", "x": cur["x"], "y": cur["y"], "t": cur["t"]})
                i += 1

        # Convert absolute timestamps to delays (seconds since previous event)
        actions = []
        last_t = self.start_time
        for ev in merged:
            actions.append({
                "type": ev["type"],
                "x": ev["x"],
                "y": ev["y"],
                "delay": round(ev["t"] - last_t, 3),
            })
            last_t = ev["t"]
        return actions


# ── Main application ──────────────────────────────────────────────────────────

class AutoClickerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Multi Location Auto Clicker")
        self.root.geometry("560x720")
        self.root.resizable(False, False)
        self.root.configure(bg="#1a1a2e")

        self.actions = []
        self.is_playing = False
        self.is_recording = False
        self.play_thread = None
        self.recorder = None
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
        # Title
        title_frame = tk.Frame(self.root, bg="#16213e", pady=14)
        title_frame.pack(fill=tk.X)
        tk.Label(title_frame, text="Multi Location Auto Clicker",
                 fg="#e94560", bg="#16213e", font=("Arial", 16, "bold")).pack()
        tk.Label(title_frame, text="Record real mouse activity, then play it back",
                 fg="#a8a8b3", bg="#16213e", font=("Arial", 9)).pack()

        # Status bar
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
                 text="   #   Type        X        Y       Delay",
                 bg="#16213e", fg="#a8a8b3", font=("Courier", 10)).pack(side=tk.LEFT, padx=5)

        list_container = tk.Frame(list_frame, bg="#1a1a2e")
        list_container.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(list_container)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.action_listbox = tk.Listbox(
            list_container,
            yscrollcommand=scrollbar.set,
            font=("Courier", 10), height=8,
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
            state="readonly", font=("Arial", 10), width=24,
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
            ("F6",  "Start / stop recording (interactive — your real clicks)"),
            ("F7",  "Play back the recorded sequence"),
            ("F8",  "Stop playback or recording"),
            ("Esc", "Stop everything"),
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
        keyboard.add_hotkey("esc", self.stop_all)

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
        # Brief delay so the F6 keypress isn't visually distracting
        self.root.after(120, self.recorder.start)

    def _on_record_count(self, n):
        if self.rec_indicator_var:
            self.root.after(0, lambda: self.rec_indicator_var.set(
                f"● REC   {n} click{'s' if n != 1 else ''}"))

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
            if n else "No clicks recorded — press F6 to try again"
        )

    def _show_rec_indicator(self):
        self.rec_indicator = tk.Toplevel(self.root)
        self.rec_indicator.attributes("-topmost", True)
        self.rec_indicator.overrideredirect(True)
        self.rec_indicator.geometry("+30+30")
        self.rec_indicator.configure(bg="#000000")
        self.rec_indicator_var = tk.StringVar(value="● REC   0 clicks")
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

        # Modern format
        if "actions" in data:
            self.actions = [dict(a) for a in data["actions"]]
        # Legacy format from earlier versions: list of [x, y] coordinates with a global delay
        elif "coordinates" in data:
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

    def _refresh_listbox(self):
        self.action_listbox.delete(0, tk.END)
        for i, a in enumerate(self.actions, 1):
            kind = "DblClick" if a["type"] == "double_click" else "Click   "
            self.action_listbox.insert(
                tk.END,
                f"  {i:>3}.  {kind}  {a['x']:>5}   {a['y']:>5}   +{a['delay']:.2f}s",
            )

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
        self.status_var.set("Playing back — press F8 or Esc to stop")

        self.play_thread = threading.Thread(
            target=self._play_loop, args=(speed, repeat), daemon=True
        )
        self.play_thread.start()

    def _play_loop(self, speed, repeat):
        iteration = 0
        while self.is_playing:
            for action in self.actions:
                if not self.is_playing:
                    break
                # Honor recorded delay, scaled by speed
                wait = action.get("delay", 0) / speed
                if wait > 0:
                    # Sleep in small chunks so stop is responsive
                    end = time.time() + wait
                    while self.is_playing and time.time() < end:
                        time.sleep(min(0.05, end - time.time()))
                if not self.is_playing:
                    break
                if action["type"] == "double_click":
                    pyautogui.doubleClick(action["x"], action["y"])
                else:
                    pyautogui.click(action["x"], action["y"])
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
