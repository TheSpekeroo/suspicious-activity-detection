#!/usr/bin/env python3
import os
import json
import sys
import multiprocessing as mp
import threading
import collections
import time
import cv2
import numpy as np
import subprocess
import re
from pathlib import Path
from functools import partial
from queue import Queue, Empty

# --- GUI Imports ---
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk

# --- Hailo Imports ---
from pose_estimation_utils import PoseEstPostProcessing

def load_calibration_config(filepath='config.json'):
    if not os.path.exists(filepath):
        print(f"[WARNING] {filepath} not found! Run the Calibration GUI first.")
        return {
            "global_settings": {"save_frames": True, "wiener_filter": False},
            "zones": {
                "intrusion": {"x1": 0, "y1": 0, "x2": 640, "y2": 480},
                "climbing": {"x1": 0, "y1": 0, "x2": 640, "y2": 100},
                "gate_latch": {"x1": 300, "y1": 200, "x2": 340, "y2": 240}
            },
            "parameters": {
                "intrusion_timer": 5.0,
                "climbing_timer": 3.0,
                "gate_timer": 3.0,
                "scouting_deadzone": 20,
                "scouting_reversals": 6,
                "package_timer": 1.5,
                "sabotage_brightness": 50
            }
        }
    with open(filepath, 'r') as f:
        return json.load(f)

system_config = load_calibration_config()

repo_root = None
for p in Path(__file__).resolve().parents:
    if (p / "hailo_apps" / "config" / "config_manager.py").exists():
        repo_root = p
        break
if repo_root is not None:
    sys.path.insert(0, str(repo_root))

from hailo_apps.python.core.common.hailo_logger import get_logger, init_logging, level_from_args
from hailo_apps.python.core.common.hailo_inference import HailoInfer
from hailo_apps.python.core.common.core import handle_and_resolve_args
from hailo_apps.python.core.common.parser import get_standalone_parser
from hailo_apps.python.core.common.toolbox import (
    InputContext, VisualizationSettings, init_input_source,
    preprocess, FrameRateTracker, stop_after_timeout
)
from hailo_apps.python.core.common.defines import (
    MAX_INPUT_QUEUE_SIZE, MAX_OUTPUT_QUEUE_SIZE, MAX_ASYNC_INFER_JOBS
)

APP_NAME = Path(__file__).stem
logger = get_logger(__name__)

# ==========================================
# PRE-LAUNCHER: CAMERA DETECTOR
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
        tk.Button(self.root, text="Initialize Security AI", command=self.launch, 
                  font=("Arial", 11, "bold"), bg="#4CAF50", fg="white").pack(pady=15)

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
                if not line.startswith('/dev/'): current_cam_name = line.replace(':', '')
                elif line.startswith('/dev/video'):
                    match = re.search(r'/dev/video(\d+)', line)
                    if match:
                        idx = int(match.group(1))
                        if "bcm2835-codec" not in current_cam_name.lower() and "isp" not in current_cam_name.lower():
                            candidates.append((idx, current_cam_name))
        except Exception:
            for i in range(15):
                if os.path.exists(f"/dev/video{i}"): candidates.append((i, "Generic Video Device"))

        for idx, name in candidates:
            cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
            if cap.isOpened():
                for _ in range(3):
                    ret, _ = cap.read()
                    if ret:
                        valid_cameras[f"[Working] {name} (Index {idx})"] = idx
                        break
                    time.sleep(0.1)
            cap.release()
        return valid_cameras

    def launch(self):
        selection = self.cam_var.get()
        if selection in self.cam_dict:
            self.selected_index = self.cam_dict[selection]
            self.root.destroy() 


def parse_args():
    parser = get_standalone_parser()
    parser.description = "Pose estimation using Hailo inference with YOLOv8-pose models."
    parser.add_argument("--class-num", "-cn", type=int, default=1, help="Number of classes. Defaults to 1.")
    return parser.parse_args()

def inference_callback(completion_info, bindings_list: list, input_batch: list, output_queue: mp.Queue) -> None:
    if completion_info.exception:
        logger.error(f'Inference error: {completion_info.exception}')
    else:
        for i, bindings in enumerate(bindings_list):
            if len(bindings._output_names) == 1:
                result = bindings.output().get_buffer()
            else:
                result = {name: np.expand_dims(bindings.output(name).get_buffer(), axis=0) for name in bindings._output_names}
            output_queue.put((input_batch[i], result))

def infer(hailo_inference, input_queue, output_queue, stop_event):
    pending_jobs = collections.deque()
    
    while not stop_event.is_set():
        try:
            # Wake up every 0.5s to check if the GUI is trying to close
            next_batch = input_queue.get(timeout=0.5)
        except Empty:
            continue
            
        if not next_batch: 
            break 

        input_batch, preprocessed_batch = next_batch
        inference_callback_fn = partial(inference_callback, input_batch=input_batch, output_queue=output_queue)

        while len(pending_jobs) >= MAX_ASYNC_INFER_JOBS:
            try:
                pending_jobs.popleft().wait(10000)
            except Exception:
                pass

        try:
            job = hailo_inference.run(preprocessed_batch, inference_callback_fn)
            pending_jobs.append(job)
        except Exception:
            break

    # --- SAFE SHUTDOWN ---
    while pending_jobs:
        try:
            pending_jobs.popleft().wait(500)
        except Exception:
            pass

    try:
        hailo_inference.close()
    except Exception:
        pass
        
    try:
        output_queue.put(None, timeout=1)
    except Exception:
        pass

# ==========================================
# GLOBAL VARIABLES, STORAGE & LOGGING
# ==========================================
SAVE_FRAMES_ENABLED = system_config.get("global_settings", {}).get("save_frames", False)
ALERTS_DIR = os.path.join(str(Path.home()), "Desktop", "Security_Alerts")
if SAVE_FRAMES_ENABLED:
    os.makedirs(ALERTS_DIR, exist_ok=True)

alert_logs = [] # Global buffer to communicate with the Tkinter UI

zone_entry_time, alert_triggered = None, False
INTRUSION_TIME_THRESHOLD = system_config["parameters"]["intrusion_timer"]

camera_covered_time, camera_covered_alert = None, False
BRIGHTNESS_THRESHOLD = system_config["parameters"]["sabotage_brightness"] 

last_nose_x, scouting_direction, scouting_reversal_count, scouting_alert, scouting_last_move_time = None, None, 0, False, None
NOSE_DEADZONE = system_config["parameters"]["scouting_deadzone"]
SCOUTING_REVERSALS_LIMIT = system_config["parameters"]["scouting_reversals"]

gate_latch_time, gate_latch_alert = None, False
LATCH_TIME_THRESHOLD = system_config["parameters"]["gate_timer"]  

climb_entry_time, climb_alert = None, False
CLIMB_TIME_THRESHOLD = system_config["parameters"]["climbing_timer"]  

package_drop_time, package_alert = None, False
PACKAGE_TIME_THRESHOLD = system_config["parameters"]["package_timer"] 

def apply_wiener_filter(frame, kernel_size=3, snr=25):
    temp_img = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
    y, cr, cb = cv2.split(temp_img)
    psf = np.ones((kernel_size, kernel_size)) / (kernel_size**2)
    psf_pad = np.zeros_like(y, dtype=float)
    psf_pad[:kernel_size, :kernel_size] = psf
    y_fft = np.fft.fft2(y)
    psf_fft = np.fft.fft2(psf_pad)
    psf_fft_conj = np.conj(psf_fft)
    wiener_filter = psf_fft_conj / (np.abs(psf_fft)**2 + (1.0/snr))
    result_fft = y_fft * wiener_filter
    y_deblurred = np.abs(np.fft.ifft2(result_fft))
    y_deblurred = np.uint8(np.clip(y_deblurred, 0, 255))
    result_frame = cv2.merge([y_deblurred, cr, cb])
    return cv2.cvtColor(result_frame, cv2.COLOR_YCrCb2BGR)

def custom_post_process_wrapper(raw_frame, raw_results, pose_processor, class_num, model_height, model_width):
    global alert_logs
    global zone_entry_time, alert_triggered
    global camera_covered_time, camera_covered_alert
    global last_nose_x, scouting_direction, scouting_reversal_count, scouting_alert, scouting_last_move_time
    global gate_latch_time, gate_latch_alert
    global climb_entry_time, climb_alert
    global package_drop_time, package_alert
    
    def log_event(msg):
        timestamp = time.strftime("%H:%M:%S")
        full_msg = f"[{timestamp}] {msg}"
        if not alert_logs or alert_logs[-1] != full_msg:
            alert_logs.append(full_msg)

    if system_config.get("global_settings", {}).get("wiener_filter", False):
        raw_frame = apply_wiener_filter(raw_frame)

    orig_h, orig_w = raw_frame.shape[:2]
    current_time = time.time()
    new_alerts_this_frame = []
    
    # 1. CAMERA SABOTAGE
    gray_frame = cv2.cvtColor(raw_frame, cv2.COLOR_BGR2GRAY)
    avg_brightness = np.mean(gray_frame)

    if avg_brightness < BRIGHTNESS_THRESHOLD:
        if camera_covered_time is None: camera_covered_time = current_time
        elif (current_time - camera_covered_time) > 2.0 and not camera_covered_alert: 
            camera_covered_alert = True
            new_alerts_this_frame.append("Sabotage")
            log_event("CRITICAL: Camera obstructed or blinded.")
    else:
        camera_covered_time, camera_covered_alert = None, False

    if camera_covered_alert:
        cv2.putText(raw_frame, "ALERT: CAMERA COVERED!", (int(orig_w*0.1), int(orig_h*0.5)), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 3)

    # GEOMETRY
    zx1, zy1 = int(system_config["zones"]["intrusion"]["x1"]), int(system_config["zones"]["intrusion"]["y1"])
    zx2, zy2 = int(system_config["zones"]["intrusion"]["x2"]), int(system_config["zones"]["intrusion"]["y2"])
    cx1, cy1 = int(system_config["zones"]["climbing"]["x1"]), int(system_config["zones"]["climbing"]["y1"])
    cx2, cy2 = int(system_config["zones"]["climbing"]["x2"]), int(system_config["zones"]["climbing"]["y2"])
    gx1, gy1 = int(system_config["zones"]["gate_latch"]["x1"]), int(system_config["zones"]["gate_latch"]["y1"])
    gx2, gy2 = int(system_config["zones"]["gate_latch"]["x2"]), int(system_config["zones"]["gate_latch"]["y2"])
    
    results = pose_processor.post_process(raw_results, model_height, model_width, class_num)
    person_scores = results['scores'][0]
    kpts = results['keypoints'][0]
    joint_scores = results['joint_scores'][0]
    
    current_frame_occupied, is_touching_latch, is_climbing, is_reaching_down = False, False, False, False
    
    if not camera_covered_alert:
        for i in range(len(person_scores)):
            if person_scores[i][0] > 0.5:
                mapped_kpts = pose_processor.map_keypoints_to_original_coords(kpts[i].copy(), orig_w, orig_h, model_width, model_height)
                
                for j in range(17):
                    x, y = int(mapped_kpts[j][0]), int(mapped_kpts[j][1])
                    if joint_scores[i][j][0] > 0.5:
                        if (zx1 < x < zx2) and (zy1 < y < zy2): current_frame_occupied = True
                        if (cx1 < x < cx2) and (cy1 < y < cy2): is_climbing = True
                        if j in [9, 10] and (gx1 < x < gx2) and (gy1 < y < gy2): is_touching_latch = True
                
                l_wrist_y, l_wrist_conf = int(mapped_kpts[9][1]), joint_scores[i][9][0]
                r_wrist_y, r_wrist_conf = int(mapped_kpts[10][1]), joint_scores[i][10][0]
                l_knee_y, l_knee_conf = int(mapped_kpts[13][1]), joint_scores[i][13][0]
                r_knee_y, r_knee_conf = int(mapped_kpts[14][1]), joint_scores[i][14][0]

                if l_wrist_conf > 0.5 and l_knee_conf > 0.5 and l_wrist_y > l_knee_y: is_reaching_down = True
                if r_wrist_conf > 0.5 and r_knee_conf > 0.5 and r_wrist_y > r_knee_y: is_reaching_down = True

                if i == 0 and joint_scores[0][0][0] > 0.5:
                    nose_x = int(mapped_kpts[0][0])
                    if last_nose_x is None:
                        last_nose_x, scouting_last_move_time = nose_x, current_time
                    else:
                        delta_x = nose_x - last_nose_x
                        if abs(delta_x) > NOSE_DEADZONE:
                            new_dir = "RIGHT" if delta_x > 0 else "LEFT"
                            if scouting_direction is None: scouting_direction = new_dir
                            elif scouting_direction != new_dir:
                                scouting_reversal_count += 1
                                scouting_direction = new_dir
                            last_nose_x, scouting_last_move_time = nose_x, current_time

                    if scouting_reversal_count >= SCOUTING_REVERSALS_LIMIT and not scouting_alert:
                        scouting_alert = True
                        new_alerts_this_frame.append("Scouting")
                        log_event("WARNING: Reconnaissance/Scouting behavior detected.")

    # TIMERS & TRIGGERS
    if current_frame_occupied:
        if zone_entry_time is None: zone_entry_time = current_time
        elif (current_time - zone_entry_time) > INTRUSION_TIME_THRESHOLD and not alert_triggered: 
            alert_triggered = True 
            new_alerts_this_frame.append("Intrusion")
            log_event(f"ALERT: Intruder crossed main perimeter boundary (> {INTRUSION_TIME_THRESHOLD}s).")
    else:
        zone_entry_time, alert_triggered = None, False

    if is_climbing:
        if climb_entry_time is None: climb_entry_time = current_time
        elif (current_time - climb_entry_time) > CLIMB_TIME_THRESHOLD and not climb_alert: 
            climb_alert = True
            new_alerts_this_frame.append("Climbing")
            log_event("ALERT: Wall scaling or jumping detected.")
    else:
        climb_entry_time, climb_alert = None, False

    if scouting_last_move_time is not None and (current_time - scouting_last_move_time) > 5.0:
        last_nose_x, scouting_direction, scouting_reversal_count, scouting_alert = None, None, 0, False

    if is_touching_latch:
        if gate_latch_time is None: gate_latch_time = current_time
        elif (current_time - gate_latch_time) > LATCH_TIME_THRESHOLD and not gate_latch_alert: 
            gate_latch_alert = True
            new_alerts_this_frame.append("GateTampering")
            log_event("ALERT: Tampering with gate latch mechanism.")
    else:
        gate_latch_time, gate_latch_alert = None, False

    if is_reaching_down:
        if package_drop_time is None:
            package_drop_time, package_alert = current_time, False
            log_event("Notice: Person reaching toward the ground...")
        elif (current_time - package_drop_time) > PACKAGE_TIME_THRESHOLD and not package_alert:
            package_alert = True
            new_alerts_this_frame.append("SuspiciousPackage")
            log_event("ALERT: SUSPICIOUS PACKAGE DROP OR PICKUP.")
    else:
        package_drop_time, package_alert = None, False

    # VISUALS & GRAPHICS
    cv2.rectangle(raw_frame, (zx1, zy1), (zx2, zy2), (0, 0, 255) if alert_triggered else (0, 165, 255) if current_frame_occupied else (0, 255, 0), 2)
    cv2.rectangle(raw_frame, (cx1, cy1), (cx2, cy2), (0, 0, 255) if climb_alert else (0, 165, 255) if is_climbing else (255, 0, 255), 2)
    cv2.rectangle(raw_frame, (gx1, gy1), (gx2, gy2), (0, 0, 255) if gate_latch_alert else (0, 165, 255) if is_touching_latch else (255, 0, 0), 2)

    y_offset = 50
    if alert_triggered:
        cv2.putText(raw_frame, "ALERT: INTRUDER IN ZONE!", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2); y_offset += 40
    if climb_alert:
        cv2.putText(raw_frame, "ALERT: CLIMBING DETECTED!", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2); y_offset += 40
    if scouting_alert:
        cv2.putText(raw_frame, "ALERT: SCOUTING!", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2); y_offset += 40
    elif scouting_reversal_count > 0:
        cv2.putText(raw_frame, f"Reversals: {scouting_reversal_count}/{SCOUTING_REVERSALS_LIMIT}", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 165, 255), 2); y_offset += 40
    if gate_latch_alert:
        cv2.putText(raw_frame, "ALERT: GATE TAMPERING!", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2); y_offset += 40
    if package_alert:
        cv2.putText(raw_frame, "ALERT: SUSPICIOUS PACKAGE!", (50, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2); y_offset += 40

    if new_alerts_this_frame and SAVE_FRAMES_ENABLED:
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        tags = "_".join(new_alerts_this_frame)
        filename = f"ALERT_{tags}_{timestamp}.jpg"
        filepath = os.path.join(ALERTS_DIR, filename)
        cv2.imwrite(filepath, raw_frame)
        log_event(f"Evidentiary Frame Captured -> {filename}")

    return pose_processor.visualize_pose_estimation_result(results, raw_frame, model_height, model_width)


# ==========================================
# MAIN DASHBOARD GUI
# ==========================================
class SecurityGUI:
    def __init__(self, root, output_queue, callback, stop_event):
        self.root = root
        self.output_queue = output_queue
        self.callback = callback
        self.stop_event = stop_event
        
        # --- Top Navigation Bar ---
        top_frame = tk.Frame(self.root, bg="#1e1e1e", height=45)
        top_frame.pack(side=tk.TOP, fill=tk.X)
        tk.Label(top_frame, text="Hailo-8 Edge Security Monitor", fg="white", bg="#1e1e1e", font=("Arial", 14, "bold")).pack(side=tk.LEFT, padx=15)
        
        # The requested 'X' button
        close_btn = tk.Button(top_frame, text="  ✖  ", bg="#D32F2F", fg="white", font=("Arial", 12, "bold"), 
                              command=self.close_app, borderwidth=0)
        close_btn.pack(side=tk.RIGHT, padx=10, pady=5)

        # --- Body Layout ---
        body_frame = tk.Frame(self.root, bg="#2b2b2b")
        body_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        
        # Left Side: Video Canvas
        self.canvas_w, self.canvas_h = 640, 480
        self.canvas = tk.Canvas(body_frame, bg="black", width=self.canvas_w, height=self.canvas_h, highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, padx=15, pady=15)
        self.image_id = self.canvas.create_image(0, 0, anchor=tk.NW)
        
        # Right Side: Dedicated Text Area for Logs
        log_frame = tk.Frame(body_frame, bg="#2b2b2b")
        log_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 15), pady=15)
        tk.Label(log_frame, text="Activity & Event Log", bg="#2b2b2b", fg="#00A5FF", font=("Arial", 12, "bold")).pack(anchor=tk.NW, pady=(0, 5))
        
        # Scrollable Text Widget
        self.log_area = tk.Text(log_frame, bg="#1e1e1e", fg="#00FF00", font=("Courier", 10), state=tk.NORMAL, wrap=tk.WORD)
        self.log_area.pack(fill=tk.BOTH, expand=True)
        self.log_area.insert(tk.END, "System Initialized. Awaiting Events...\n-----------------------------------\n")
        
        self.update_video()
        
    def update_video(self):
        global alert_logs
        if self.stop_event.is_set():
            return # Stop the video loop entirely
            
        try:
            item = self.output_queue.get_nowait()
            if item is None:
                self.close_app()
                return
                
            input_frame, inference_result = item
            frame_with_detections = self.callback(input_frame, inference_result)
            
            frame_resized = cv2.resize(frame_with_detections, (self.canvas_w, self.canvas_h))
            rgb_frame = cv2.cvtColor(frame_resized, cv2.COLOR_BGR2RGB)
            
            self.img = ImageTk.PhotoImage(image=Image.fromarray(rgb_frame))
            self.canvas.itemconfig(self.image_id, image=self.img)
            
        except Empty:
            pass
            
        while alert_logs:
            msg = alert_logs.pop(0)
            self.log_area.insert(tk.END, msg + "\n")
            self.log_area.see(tk.END) 
            
        self.root.after(15, self.update_video)
        
    def close_app(self):
        self.log_area.insert(tk.END, "\n[SYSTEM] Shutting down AI engine safely...")
        self.root.update()
        self.stop_event.set()
        
        # Immediately destroy the window so it doesn't freeze on the screen
        self.root.destroy()
        self.root.quit()


def run_inference_pipeline(net, class_num, input_context: InputContext, visualization_settings: VisualizationSettings, show_fps: bool = False, time_to_run: int | None = None) -> None:
    input_queue = Queue(MAX_INPUT_QUEUE_SIZE)
    output_queue = Queue(MAX_OUTPUT_QUEUE_SIZE)

    pose_post_processing = PoseEstPostProcessing(max_detections=300, score_threshold=0.001, nms_iou_thresh=0.7, regression_length=15, strides=[8, 16, 32])
    stop_event = threading.Event()

    hailo_inference = HailoInfer(net, input_context.batch_size, output_type="FLOAT32")
    height, width, _ = hailo_inference.get_input_shape()

    custom_callback = partial(custom_post_process_wrapper, pose_processor=pose_post_processing, class_num=class_num, model_height=height, model_width=width)

    preprocess_thread = threading.Thread(target=preprocess, args=(input_context, input_queue, width, height, None, stop_event,), name="preprocess-thread")
    infer_thread = threading.Thread(target=infer, args=(hailo_inference, input_queue, output_queue, stop_event), name="infer-thread")

    preprocess_thread.start()
    infer_thread.start()

    if time_to_run is not None:
        threading.Thread(target=stop_after_timeout, args=(stop_event, time_to_run), name="timer-thread", daemon=True).start()

    try:
        main_root = tk.Tk()
        main_root.title("Security AI")
        main_root.configure(bg="#2b2b2b")
        
        app = SecurityGUI(main_root, output_queue, custom_callback, stop_event)
        main_root.protocol("WM_DELETE_WINDOW", app.close_app)
        
        main_root.mainloop()
    finally:
        stop_event.set()
        # Give threads 2 seconds to close nicely...
        preprocess_thread.join(timeout=2.0)
        infer_thread.join(timeout=2.0)
        logger.success("Processing completed successfully.")
        
        # Force kill the script to release the USB camera and Hailo chip from memory
        os._exit(0)

def main() -> None:
    # 1. Run the Camera Selector Dialog First
    setup_root = tk.Tk()
    selector = CameraSelector(setup_root)
    setup_root.mainloop()
    
    if selector.selected_index is None:
        print("[INFO] Setup aborted. Exiting.")
        sys.exit(0)

    # 2. Proceed with Hailo Pipeline
    args = parse_args()
    args.input = f"/dev/video{selector.selected_index}" # Force the correct index
    
    init_logging(level=level_from_args(args))
    handle_and_resolve_args(args, APP_NAME)

    input_context = init_input_source(InputContext(input_src=args.input, batch_size=args.batch_size, resolution=args.camera_resolution, frame_rate=args.frame_rate, video_unpaced=args.video_unpaced))
    visualization_settings = VisualizationSettings(output_dir=args.output_dir, save_stream_output=args.save_output, output_resolution=args.output_resolution, no_display=args.no_display)

    run_inference_pipeline(net=args.hef_path, class_num=args.class_num, input_context=input_context, visualization_settings=visualization_settings, show_fps=args.show_fps, time_to_run=args.time_to_run)

if __name__ == "__main__":
    main()