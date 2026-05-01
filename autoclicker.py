import json
import os
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import pyautogui
import keyboard
import threading
import time

PIN_R = 15
PIN_FILL = "#e94560"
PIN_OUTLINE = "#ffffff"
OVERLAY_ALPHA = 0.50

PRESETS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets.json")


class SelectionOverlay:
    """
    Fullscreen semi-transparent canvas.
    Left-click  → drop a numbered pin (add coordinate).
    Right-click → remove nearest pin.
    Esc         → close and sync coords back to the main app.
    """

    def __init__(self, parent, existing_coords, on_done):
        self.parent = parent
        self.coords = list(existing_coords)
        self.on_done = on_done

        self.win = tk.Toplevel(parent)
        self.win.attributes("-fullscreen", True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", OVERLAY_ALPHA)
        self.win.configure(bg="#0d0d1a")
        self.win.overrideredirect(True)
        self.win.focus_force()

        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()

        self.canvas = tk.Canvas(
            self.win, bg="#0d0d1a",
            width=sw, height=sh,
            highlightthickness=0,
            cursor="crosshair",
        )
        self.canvas.pack()

        self._draw_banner(sw)

        for i, (x, y) in enumerate(self.coords):
            self._draw_pin(x, y, i + 1)

        self.canvas.bind("<Button-1>", self._on_add)
        self.canvas.bind("<Button-3>", self._on_remove)
        self.win.bind("<Escape>", lambda _e: self._close())

    def _draw_banner(self, sw):
        self.canvas.create_rectangle(0, 0, sw, 44, fill="#16213e", outline="")
        self.canvas.create_text(
            sw // 2, 22,
            text="Left-click to add pin   |   Right-click pin to remove   |   Esc to finish",
            fill="#e2e2e2", font=("Arial", 12, "bold"),
            tags="banner",
        )

    def _draw_pin(self, x, y, number):
        r = PIN_R
        self.canvas.create_oval(
            x - r, y - r, x + r, y + r,
            fill=PIN_FILL, outline=PIN_OUTLINE, width=2,
            tags=f"pin{number}",
        )
        self.canvas.create_text(
            x, y,
            text=str(number),
            fill="#ffffff", font=("Arial", 9, "bold"),
            tags=f"pin{number}",
        )

    def _redraw_pins(self):
        self.canvas.delete("all")
        sw = self.win.winfo_screenwidth()
        self._draw_banner(sw)
        for i, (x, y) in enumerate(self.coords):
            self._draw_pin(x, y, i + 1)

    def _on_add(self, event):
        if event.y < 48:
            return
        self.coords.append((event.x, event.y))
        self._draw_pin(event.x, event.y, len(self.coords))

    def _on_remove(self, event):
        if not self.coords:
            return
        nearest = min(
            range(len(self.coords)),
            key=lambda i: (self.coords[i][0] - event.x) ** 2
                        + (self.coords[i][1] - event.y) ** 2,
        )
        px, py = self.coords[nearest]
        if ((px - event.x) ** 2 + (py - event.y) ** 2) ** 0.5 <= PIN_R * 2.5:
            self.coords.pop(nearest)
            self._redraw_pins()

    def _close(self):
        self.on_done(self.coords)
        self.win.destroy()


# ── Main application ──────────────────────────────────────────────────────────

class AutoClickerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Multi Location Auto Clicker")
        self.root.geometry("520x700")
        self.root.resizable(False, False)
        self.root.configure(bg="#1a1a2e")

        self.coordinates = []
        self.is_clicking = False
        self.click_thread = None
        self.presets = self._load_presets_file()

        self.setup_ui()
        self.setup_hotkeys()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── Preset persistence ────────────────────────────────────────────────────

    def _load_presets_file(self):
        if os.path.exists(PRESETS_FILE):
            try:
                with open(PRESETS_FILE, "r") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError):
                pass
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
        tk.Label(title_frame, text="Automate clicks at multiple screen locations",
                 fg="#a8a8b3", bg="#16213e", font=("Arial", 9)).pack()

        # Status bar
        self.status_var = tk.StringVar(value="Ready — press F6 to open the selection overlay")
        status_frame = tk.Frame(self.root, bg="#0f3460", pady=6)
        status_frame.pack(fill=tk.X)
        tk.Label(status_frame, textvariable=self.status_var,
                 bg="#0f3460", fg="#e2e2e2", font=("Arial", 9)).pack(padx=10)

        # Coordinates list
        coord_frame = tk.LabelFrame(self.root, text=" Coordinates ",
                                    fg="#e94560", bg="#1a1a2e",
                                    font=("Arial", 10, "bold"),
                                    padx=8, pady=8)
        coord_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)

        header = tk.Frame(coord_frame, bg="#16213e")
        header.pack(fill=tk.X, pady=(0, 3))
        tk.Label(header, text="   #      X        Y  ",
                 bg="#16213e", fg="#a8a8b3", font=("Courier", 10)).pack(side=tk.LEFT, padx=5)

        list_container = tk.Frame(coord_frame, bg="#1a1a2e")
        list_container.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(list_container)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.coord_listbox = tk.Listbox(
            list_container,
            yscrollcommand=scrollbar.set,
            font=("Courier", 11), height=7,
            bg="#16213e", fg="#e2e2e2",
            selectbackground="#e94560", selectforeground="white",
            borderwidth=0, highlightthickness=0,
        )
        self.coord_listbox.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)
        scrollbar.config(command=self.coord_listbox.yview)

        list_btn_frame = tk.Frame(coord_frame, bg="#1a1a2e", pady=5)
        list_btn_frame.pack(fill=tk.X)

        tk.Button(list_btn_frame, text="Remove Selected", command=self.remove_selected,
                  bg="#e74c3c", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(list_btn_frame, text="Clear All", command=self.clear_all,
                  bg="#c0392b", fg="white", font=("Arial", 9),
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT)

        self.coord_count_var = tk.StringVar(value="0 coordinates")
        tk.Label(list_btn_frame, textvariable=self.coord_count_var,
                 bg="#1a1a2e", fg="#a8a8b3", font=("Arial", 9)).pack(side=tk.RIGHT, padx=5)

        # Settings
        settings_frame = tk.LabelFrame(self.root, text=" Settings ",
                                        fg="#e94560", bg="#1a1a2e",
                                        font=("Arial", 10, "bold"),
                                        padx=10, pady=8)
        settings_frame.pack(fill=tk.X, padx=10, pady=4)

        tk.Label(settings_frame, text="Click Delay (ms):",
                 bg="#1a1a2e", fg="#e2e2e2", font=("Arial", 10)).grid(row=0, column=0, sticky=tk.W, pady=3)
        self.delay_var = tk.StringVar(value="500")
        tk.Entry(settings_frame, textvariable=self.delay_var, width=10,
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
            state="readonly", font=("Arial", 10), width=22,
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

        self.select_btn = tk.Button(
            ctrl_frame, text="Overlay  F6", command=self.open_overlay,
            bg="#0f3460", fg="#e2e2e2", font=("Arial", 10, "bold"),
            relief=tk.FLAT, padx=12, pady=8, cursor="hand2", width=12,
        )
        self.select_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.start_btn = tk.Button(
            ctrl_frame, text="Start  F7", command=self.start_clicking,
            bg="#27ae60", fg="white", font=("Arial", 10, "bold"),
            relief=tk.FLAT, padx=12, pady=8, cursor="hand2", width=12,
        )
        self.start_btn.pack(side=tk.LEFT, padx=4)

        self.stop_btn = tk.Button(
            ctrl_frame, text="Stop  F8", command=self.stop_clicking,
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
            ("F6",  "Open selection overlay (click to add, right-click to remove)"),
            ("F7",  "Start auto-clicking"),
            ("F8",  "Stop auto-clicking"),
            ("Esc", "Close overlay / stop clicking"),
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
        keyboard.add_hotkey("f6", self.open_overlay)
        keyboard.add_hotkey("f7", self.start_clicking)
        keyboard.add_hotkey("f8", self.stop_clicking)
        keyboard.add_hotkey("esc", self.stop_clicking)

    # ── Overlay ───────────────────────────────────────────────────────────────

    def open_overlay(self):
        if self.is_clicking:
            return
        self.root.after(0, self._launch_overlay)

    def _launch_overlay(self):
        SelectionOverlay(self.root, self.coordinates, self._on_overlay_done)

    def _on_overlay_done(self, new_coords):
        self.coordinates = new_coords
        self._refresh_listbox()
        n = len(self.coordinates)
        self.coord_count_var.set(f"{n} coordinate{'s' if n != 1 else ''}")
        self.status_var.set(
            f"{n} coordinate{'s' if n != 1 else ''} saved — press F7 to start"
            if n else "No coordinates — press F6 to open the overlay"
        )

    # ── Preset actions ────────────────────────────────────────────────────────

    def _refresh_preset_list(self):
        names = sorted(self.presets.keys())
        self.preset_combo["values"] = names
        if names and self.preset_var.get() not in names:
            self.preset_var.set(names[0])

    def save_preset(self):
        name = simpledialog.askstring(
            "Save Preset",
            "Enter a name for this preset:",
            initialvalue=self.preset_var.get() or "",
            parent=self.root,
        )
        if not name:
            return
        name = name.strip()
        if not name:
            return
        if name in self.presets and not messagebox.askyesno(
            "Overwrite?", f'Preset "{name}" already exists. Overwrite?', parent=self.root
        ):
            return

        self.presets[name] = {
            "coordinates": list(self.coordinates),
            "delay": self.delay_var.get(),
            "repeat": self.repeat_var.get(),
        }
        self._save_presets_file()
        self._refresh_preset_list()
        self.preset_var.set(name)
        self.status_var.set(f'Preset "{name}" saved ({len(self.coordinates)} coordinates)')

    def load_preset(self):
        name = self.preset_var.get()
        if not name or name not in self.presets:
            messagebox.showinfo("No Preset", "Select a preset from the dropdown first.", parent=self.root)
            return
        data = self.presets[name]
        self.coordinates = [tuple(c) for c in data["coordinates"]]
        self.delay_var.set(data.get("delay", "500"))
        self.repeat_var.set(data.get("repeat", "1"))
        self._refresh_listbox()
        n = len(self.coordinates)
        self.coord_count_var.set(f"{n} coordinate{'s' if n != 1 else ''}")
        self.status_var.set(f'Loaded "{name}" — {n} coordinate{"s" if n != 1 else ""}')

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
        self.coord_listbox.delete(0, tk.END)
        for i, (x, y) in enumerate(self.coordinates, 1):
            self.coord_listbox.insert(tk.END, f"  {i:>3}.   {x:>6}   {y:>6}")

    def remove_selected(self):
        sel = self.coord_listbox.curselection()
        if not sel:
            messagebox.showinfo("No Selection", "Click a coordinate in the list first.")
            return
        idx = sel[0]
        self.coord_listbox.delete(idx)
        self.coordinates.pop(idx)
        self._refresh_listbox()
        n = len(self.coordinates)
        self.coord_count_var.set(f"{n} coordinate{'s' if n != 1 else ''}")
        self.status_var.set(f"Removed. {n} remaining.")

    def clear_all(self):
        if not self.coordinates:
            return
        if messagebox.askyesno("Clear All", "Remove all coordinates?"):
            self.coordinates.clear()
            self.coord_listbox.delete(0, tk.END)
            self.coord_count_var.set("0 coordinates")
            self.status_var.set("All coordinates cleared")

    # ── Clicking ──────────────────────────────────────────────────────────────

    def start_clicking(self):
        if not self.coordinates:
            messagebox.showwarning("No Coordinates", "Add at least one coordinate first.")
            return
        if self.is_clicking:
            return
        try:
            delay = max(0.05, int(self.delay_var.get()) / 1000.0)
            repeat = int(self.repeat_var.get())
        except ValueError:
            messagebox.showerror("Invalid Input", "Delay and repeat count must be integers.")
            return

        self.is_clicking = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL, bg="#e74c3c")
        self.status_var.set("Auto-clicking active — press F8 or Esc to stop")

        self.click_thread = threading.Thread(
            target=self._click_loop, args=(delay, repeat), daemon=True
        )
        self.click_thread.start()

    def _click_loop(self, delay, repeat):
        total = 0
        iteration = 0
        while self.is_clicking:
            for x, y in self.coordinates:
                if not self.is_clicking:
                    break
                pyautogui.click(x, y)
                total += 1
                self.root.after(0, lambda c=total, r=iteration + 1:
                                self.status_var.set(f"Clicking — {c} clicks | round {r}"))
                time.sleep(delay)
            iteration += 1
            if repeat > 0 and iteration >= repeat:
                break
        self.root.after(0, self._on_stopped)

    def _on_stopped(self):
        self.is_clicking = False
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED, bg="#7f8c8d")
        self.status_var.set("Stopped — press F6 to edit coordinates or F7 to restart")

    def stop_clicking(self):
        self.is_clicking = False

    def on_close(self):
        self.is_clicking = False
        keyboard.unhook_all()
        self.root.destroy()


def main():
    pyautogui.FAILSAFE = True
    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
