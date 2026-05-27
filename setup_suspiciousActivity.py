import cv2
import json
import time
import subprocess
import re
import os
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk

# ==========================================
# LAUNCHER: HARDWARE DETECTION DIALOG
# ==========================================
class CameraSelector:
    def __init__(self, root):
        self.root = root
        self.root.title("Hardware Setup")
        self.root.configure(bg="#2b2b2b")
        self.root.geometry("450x200")
        
        self.selected_index = None
        
        self.status_label = tk.Label(root, text="Scanning and testing active cameras...", 
                                     bg="#2b2b2b", fg="#00A5FF", font=("Arial", 12, "bold"))
        self.status_label.pack(pady=(20, 10))
        
        self.cam_var = tk.StringVar()
        self.cam_dropdown = ttk.Combobox(root, textvariable=self.cam_var, state="readonly", width=50, font=("Arial", 10))
        
        self.root.after(100, self.perform_scan)

    def perform_scan(self):
        self.cam_dict = self.scan_and_test_cameras()
        
        if self.cam_dict:
            self.cam_dropdown['values'] = list(self.cam_dict.keys())
            self.cam_dropdown.current(0)
            self.status_label.config(text="Select Video Input Device:", fg="white")
        else:
            self.cam_dropdown['values'] = ["No working cameras found"]
            self.cam_dropdown.current(0)
            self.status_label.config(text="Hardware Error:", fg="#FF0000")
            
        self.cam_dropdown.pack(pady=10, padx=20)
        
        self.launch_btn = tk.Button(self.root, text="Initialize System", command=self.launch, 
                                    font=("Arial", 11, "bold"), bg="#4CAF50", fg="white")
        self.launch_btn.pack(pady=15)

    def scan_and_test_cameras(self):
        valid_cameras = {}
        candidates = []
        try:
            result = subprocess.run(['v4l2-ctl', '--list-devices'], capture_output=True, text=True)
            lines = result.stdout.split('\n')
            current_cam_name = "Unknown Device"
            for line in lines:
                line = line.strip()
                if not line: continue
                if not line.startswith('/dev/'):
                    current_cam_name = line.replace(':', '')
                elif line.startswith('/dev/video'):
                    match = re.search(r'/dev/video(\d+)', line)
                    if match:
                        idx = int(match.group(1))
                        if "bcm2835-codec" not in current_cam_name.lower() and "isp" not in current_cam_name.lower():
                            candidates.append((idx, current_cam_name))
        except Exception:
            for i in range(15):
                if os.path.exists(f"/dev/video{i}"):
                    candidates.append((i, f"Generic Video Device"))

        for idx, name in candidates:
            cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
            if cap.isOpened():
                for _ in range(3):
                    ret, _ = cap.read()
                    if ret:
                        display_name = f"[Working] {name} (Index {idx})"
                        valid_cameras[display_name] = idx
                        break
                    time.sleep(0.1)
            cap.release()
        return valid_cameras

    def launch(self):
        selection = self.cam_var.get()
        if selection in self.cam_dict:
            self.selected_index = self.cam_dict[selection]
            self.root.destroy() 
        else:
            print("[ERROR] Please select a valid camera.")


# ==========================================
# MAIN GUI: CALIBRATION INTERFACE
# ==========================================
class CalibrationGUI:
    def __init__(self, root, video_source):
        self.root = root
        self.root.title(f"Security System - Calibration Interface (Device {video_source})")
        
        self.vid = cv2.VideoCapture(video_source, cv2.CAP_V4L2)
        time.sleep(0.5) 
        
        self.cam_width = int(self.vid.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.cam_height = int(self.vid.get(cv2.CAP_PROP_FRAME_HEIGHT))
        
        self.zx1, self.zy1 = int(self.cam_width * 0.25), int(self.cam_height * 0.25)
        self.zx2, self.zy2 = int(self.cam_width * 0.75), int(self.cam_height * 0.75)
        
        self.cx1, self.cy1 = self.zx1, 0
        self.cx2, self.cy2 = self.zx2, self.zy1
        
        self.gx1, self.gy1 = int(self.cam_width * 0.45), int(self.cam_height * 0.45)
        self.gx2, self.gy2 = int(self.cam_width * 0.55), int(self.cam_height * 0.55)
        
        self.config_data = {
            "1. Main Intrusion Zone": {"Timer (s)": 5.0},
            "2. Climbing / Jumping Zone": {"Timer (s)": 3.0},
            "3. Gate Latch Zone (Tampering)": {"Timer (s)": 3.0},
            "4. Scouting Deadzones": {"Deadzone (px)": 20, "Reversals Limit": 6},
            "5. Suspicious Package (Kinematics)": {"Timer (s)": 1.5},
            "6. Camera Sabotage Threshold": {"Brightness (0-255)": 50}
        }
        
        self.handle_radius = 8  
        self.drag_data = {"active_element": None, "start_x": 0, "start_y": 0}
        self.entry_vars = {} 
        
        self.header_frame = tk.Frame(root, bg="#2b2b2b")
        self.header_frame.pack(side=tk.TOP, fill=tk.X, padx=10, pady=10)
        
        tk.Label(self.header_frame, text="Select Activity:", bg="#2b2b2b", fg="white", font=("Arial", 12, "bold")).pack(side=tk.LEFT, padx=(0, 10))
        
        self.activity_var = tk.StringVar()
        self.activity_dropdown = ttk.Combobox(self.header_frame, textvariable=self.activity_var, state="readonly", width=35)
        self.activity_dropdown['values'] = list(self.config_data.keys())
        self.activity_dropdown.current(0)
        self.activity_dropdown.pack(side=tk.LEFT)
        self.activity_dropdown.bind("<<ComboboxSelected>>", self.on_activity_select)

        tk.Button(self.header_frame, text="Export & Exit", command=self.export_and_exit, 
                  font=("Arial", 10, "bold"), bg="#D32F2F", fg="white").pack(side=tk.RIGHT)

        self.video_frame = tk.Frame(root, bg="black")
        self.video_frame.pack(side=tk.TOP, padx=10, pady=(0, 10))
        self.canvas = tk.Canvas(self.video_frame, width=self.cam_width, height=self.cam_height, cursor="cross", bg="black")
        self.canvas.pack()
        self.image_id = self.canvas.create_image(0, 0, anchor=tk.NW)
        
        self.canvas.bind("<ButtonPress-1>", self.on_mouse_down)
        self.canvas.bind("<B1-Motion>", self.on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)

        self.control_frame = tk.Frame(root, bg="#2b2b2b")
        self.control_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)
        
        self.coord_label = tk.Label(self.control_frame, text="", bg="#2b2b2b", font=("Courier", 14, "bold"))
        self.coord_label.pack(pady=(0, 5))

        # --- NEW: Frame Capture Toggle ---
        self.save_frames_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self.control_frame, text="Enable Image Capture on Alert (Saves to Desktop)", 
                       variable=self.save_frames_var, bg="#2b2b2b", fg="#4CAF50", selectcolor="#2b2b2b", 
                       font=("Arial", 10, "bold")).pack(pady=(0, 10))

        self.settings_frame = tk.Frame(self.control_frame, bg="#2b2b2b")
        self.settings_frame.pack()
        
        self.status_msg = tk.Label(self.control_frame, text="", bg="#2b2b2b", font=("Arial", 10, "italic"))
        self.status_msg.pack(pady=5)

        self.on_activity_select(None) 
        self.update_video_stream()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        # New: Wiener Filter Toggle
        self.wiener_filter_var = tk.BooleanVar(value=False)
        tk.Checkbutton(self.control_frame, text="Enable Wiener Filter Deblurring (CPU)", 
                       variable=self.wiener_filter_var, bg="#2b2b2b", fg="#00A5FF", selectcolor="#2b2b2b", 
                       font=("Arial", 10, "bold")).pack(pady=(0, 5))

    def export_and_exit(self):
        export_data = {
            "global_settings": {
                "save_frames": self.save_frames_var.get(),
                "wiener_filter": self.wiener_filter_var.get() # Added this
            },
            "zones": {
                "intrusion":  {"x1": self.zx1, "y1": self.zy1, "x2": self.zx2, "y2": self.zy2},
                "climbing":   {"x1": self.cx1, "y1": self.cy1, "x2": self.cx2, "y2": self.cy2},
                "gate_latch": {"x1": self.gx1, "y1": self.gy1, "x2": self.gx2, "y2": self.gy2}
            },
            "parameters": {
                "intrusion_timer": self.config_data["1. Main Intrusion Zone"]["Timer (s)"],
                "climbing_timer": self.config_data["2. Climbing / Jumping Zone"]["Timer (s)"],
                "gate_timer": self.config_data["3. Gate Latch Zone (Tampering)"]["Timer (s)"],
                "scouting_deadzone": self.config_data["4. Scouting Deadzones"]["Deadzone (px)"],
                "scouting_reversals": self.config_data["4. Scouting Deadzones"]["Reversals Limit"],
                "package_timer": self.config_data["5. Suspicious Package (Kinematics)"]["Timer (s)"],
                "sabotage_brightness": self.config_data["6. Camera Sabotage Threshold"]["Brightness (0-255)"]
            }
        }
        
        with open('config.json', 'w') as json_file:
            json.dump(export_data, json_file, indent=4)
            
        print("\n[SYSTEM] Configuration successfully exported to config.json")
        self.on_closing()

    def build_dynamic_inputs(self):
        for widget in self.settings_frame.winfo_children():
            widget.destroy()
            
        self.entry_vars.clear()
        mode = self.activity_var.get()
        params = self.config_data[mode]
        
        for key, value in params.items():
            tk.Label(self.settings_frame, text=f"{key}:", bg="#2b2b2b", fg="white", font=("Arial", 12)).pack(side=tk.LEFT, padx=5)
            var = tk.StringVar(value=str(value))
            self.entry_vars[key] = var
            tk.Entry(self.settings_frame, textvariable=var, width=8, font=("Arial", 12), justify="center").pack(side=tk.LEFT, padx=5)
            
        tk.Button(self.settings_frame, text="Apply Preview", command=self.apply_settings, font=("Arial", 10, "bold"), bg="#4CAF50", fg="white").pack(side=tk.LEFT, padx=15)

    def apply_settings(self):
        mode = self.activity_var.get()
        try:
            for key, var in self.entry_vars.items():
                val = float(var.get())
                if key in ["Reversals Limit", "Deadzone (px)", "Brightness (0-255)"]:
                    val = int(val)
                self.config_data[mode][key] = val
                
            self.status_msg.config(text=f"Success: Configuration for '{mode}' updated.", fg="#00FF00")
            self.update_coord_readout()
        except ValueError:
            self.status_msg.config(text="Error: Please enter valid numerical values.", fg="#FF0000")

    def draw_interactive_zone(self):
        self.canvas.delete("ui_element")
        mode = self.activity_var.get()
        
        is_main_active = (mode == "1. Main Intrusion Zone")
        is_climb_active = (mode == "2. Climbing / Jumping Zone")
        is_gate_active = (mode == "3. Gate Latch Zone (Tampering)")
        
        box_color = "#00FF00" if is_main_active else "#006600"
        self.canvas.create_rectangle(self.zx1, self.zy1, self.zx2, self.zy2, outline=box_color, width=3 if is_main_active else 2, tags=("ui_element", "box"))
        if is_main_active: self._draw_handles(self.zx1, self.zy1, self.zx2, self.zy2, "#00A5FF", "")

        climb_color = "#FF00FF" if is_climb_active else "#660066"
        self.canvas.create_rectangle(self.cx1, self.cy1, self.cx2, self.cy2, outline=climb_color, width=3 if is_climb_active else 2, tags=("ui_element", "c_box"))
        if is_climb_active: self._draw_handles(self.cx1, self.cy1, self.cx2, self.cy2, "#FF00FF", "c_")

        gate_color = "#00FFFF" if is_gate_active else "#008888"
        self.canvas.create_rectangle(self.gx1, self.gy1, self.gx2, self.gy2, outline=gate_color, width=3 if is_gate_active else 2, tags=("ui_element", "g_box"))
        if is_gate_active: self._draw_handles(self.gx1, self.gy1, self.gx2, self.gy2, "#00FFFF", "g_")

    def _draw_handles(self, x1, y1, x2, y2, color, prefix):
        r = self.handle_radius
        self.canvas.create_oval(x1-r, y1-r, x1+r, y1+r, fill=color, tags=("ui_element", f"{prefix}tl"))
        self.canvas.create_oval(x2-r, y1-r, x2+r, y1+r, fill=color, tags=("ui_element", f"{prefix}tr"))
        self.canvas.create_oval(x1-r, y2-r, x1+r, y2+r, fill=color, tags=("ui_element", f"{prefix}bl"))
        self.canvas.create_oval(x2-r, y2-r, x2+r, y2+r, fill=color, tags=("ui_element", f"{prefix}br"))

    def update_coord_readout(self):
        mode = self.activity_var.get()
        params_str = " | ".join([f"{k}={v}" for k, v in self.config_data[mode].items()])
        
        if mode == "1. Main Intrusion Zone":
            self.coord_label.config(text=f"Intrusion: zx1={self.zx1}, zy1={self.zy1} | zx2={self.zx2}, zy2={self.zy2}\n[{params_str}]", fg="#00FF00")
        elif mode == "2. Climbing / Jumping Zone":
            self.coord_label.config(text=f"Climbing: cx1={self.cx1}, cy1={self.cy1} | cx2={self.cx2}, cy2={self.cy2}\n[{params_str}]", fg="#FF00FF")
        elif mode == "3. Gate Latch Zone (Tampering)":
            self.coord_label.config(text=f"Gate Latch: gx1={self.gx1}, gy1={self.gy1} | gx2={self.gx2}, gy2={self.gy2}\n[{params_str}]", fg="#00FFFF")
        else:
            self.coord_label.config(text=f"Global Settings Applied:\n[{params_str}]", fg="white")

    def on_mouse_down(self, event):
        mode = self.activity_var.get()
        item = self.canvas.find_withtag("current")
        if not item: return
        tags = self.canvas.gettags(item[0])
        self.drag_data["active_element"] = None
        
        prefix = ""
        if mode == "2. Climbing / Jumping Zone": prefix = "c_"
        elif mode == "3. Gate Latch Zone (Tampering)": prefix = "g_"
        elif mode != "1. Main Intrusion Zone": return
            
        if f"{prefix}tl" in tags: self.drag_data["active_element"] = f"{prefix}tl"
        elif f"{prefix}tr" in tags: self.drag_data["active_element"] = f"{prefix}tr"
        elif f"{prefix}bl" in tags: self.drag_data["active_element"] = f"{prefix}bl"
        elif f"{prefix}br" in tags: self.drag_data["active_element"] = f"{prefix}br"
        elif f"{prefix}box" in tags: self.drag_data["active_element"] = f"{prefix}box"
            
        if self.drag_data["active_element"]:
            self.drag_data["start_x"] = event.x
            self.drag_data["start_y"] = event.y

    def on_mouse_drag(self, event):
        if not self.drag_data["active_element"]: return
        dx = event.x - self.drag_data["start_x"]
        dy = event.y - self.drag_data["start_y"]
        active = self.drag_data["active_element"]
        
        if active == "tl": self.zx1 += dx; self.zy1 += dy
        elif active == "tr": self.zx2 += dx; self.zy1 += dy
        elif active == "bl": self.zx1 += dx; self.zy2 += dy
        elif active == "br": self.zx2 += dx; self.zy2 += dy
        elif active == "box": self.zx1 += dx; self.zy1 += dy; self.zx2 += dx; self.zy2 += dy
        
        elif active == "c_tl": self.cx1 += dx; self.cy1 += dy
        elif active == "c_tr": self.cx2 += dx; self.cy1 += dy
        elif active == "c_bl": self.cx1 += dx; self.cy2 += dy
        elif active == "c_br": self.cx2 += dx; self.cy2 += dy
        elif active == "c_box": self.cx1 += dx; self.cy1 += dy; self.cx2 += dx; self.cy2 += dy
        
        elif active == "g_tl": self.gx1 += dx; self.gy1 += dy
        elif active == "g_tr": self.gx2 += dx; self.gy1 += dy
        elif active == "g_bl": self.gx1 += dx; self.gy2 += dy
        elif active == "g_br": self.gx2 += dx; self.gy2 += dy
        elif active == "g_box": self.gx1 += dx; self.gy1 += dy; self.gx2 += dx; self.gy2 += dy

        self.drag_data["start_x"] = event.x
        self.drag_data["start_y"] = event.y
        
        if self.zx1 > self.zx2: self.zx1, self.zx2 = self.zx2, self.zx1
        if self.zy1 > self.zy2: self.zy1, self.zy2 = self.zy2, self.zy1
        if self.cx1 > self.cx2: self.cx1, self.cx2 = self.cx2, self.cx1
        if self.cy1 > self.cy2: self.cy1, self.cy2 = self.cy2, self.cy1
        if self.gx1 > self.gx2: self.gx1, self.gx2 = self.gx2, self.gx1
        if self.gy1 > self.gy2: self.gy1, self.gy2 = self.gy2, self.gy1
        
        self.draw_interactive_zone()
        self.update_coord_readout()

    def on_mouse_up(self, event):
        self.drag_data["active_element"] = None

    def on_activity_select(self, event):
        self.status_msg.config(text="")
        self.build_dynamic_inputs() 
        self.draw_interactive_zone()
        self.update_coord_readout()

    def update_video_stream(self):
        ret, frame = self.vid.read()
        if ret:
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            self.image = Image.fromarray(rgb_frame)
            self.photo = ImageTk.PhotoImage(image=self.image)
            self.canvas.itemconfig(self.image_id, image=self.photo)
        self.root.after(15, self.update_video_stream)

    def on_closing(self):
        if self.vid.isOpened():
            self.vid.release()
        self.root.destroy()

if __name__ == "__main__":
    setup_root = tk.Tk()
    selector = CameraSelector(setup_root)
    setup_root.mainloop()
    
    if selector.selected_index is not None:
        main_root = tk.Tk()
        main_root.configure(bg="#2b2b2b")
        app = CalibrationGUI(main_root, video_source=selector.selected_index)
        main_root.mainloop()