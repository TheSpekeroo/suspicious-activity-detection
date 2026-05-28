# 🔒 Suspicious Activity Detection via YOLOv8 Pose Estimation

A real-time security monitoring system that runs on the **Hailo-8 AI accelerator**, using **YOLOv8-pose** to detect suspicious behaviors by analyzing human joint positions relative to configurable detection zones.

---

## 📋 Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Detection Behaviors](#detection-behaviors)
- [System Architecture](#system-architecture)
- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [Configuration & Calibration](#configuration--calibration)
- [Project Structure](#project-structure)
- [How It Works](#how-it-works)

---

## Overview

This system processes a live camera feed through a YOLOv8-pose model on a Hailo-8 edge AI chip. For each detected person, it extracts 17 body keypoints (nose, wrists, knees, ankles, etc.) and evaluates their positions in real time. Alerts are raised when specific keypoints enter defined zones or when behavioral patterns (e.g., repeated head scanning, crouching to place an object) are detected.

A **Tkinter-based GUI** displays the live annotated feed alongside a scrollable activity log. A separate **calibration tool** allows you to visually define detection zones and tune all alert thresholds directly on the camera frame — no manual editing of config files required.

---

## Features

- 🤖 **Hailo-8 accelerated inference** — YOLOv8-pose runs entirely on the edge AI chip
- 📐 **Configurable detection zones** — drag-and-drop calibration GUI for zone placement
- 🧠 **Six distinct threat detectors** — each with independently tunable timers and thresholds
- 🖥️ **Live security dashboard** — annotated video feed + timestamped event log
- 📸 **Evidentiary frame capture** — alert frames automatically saved to Desktop with tags
- 🔧 **Wiener filter deblurring** — optional CPU-side deblur for low-quality cameras
- 🎥 **Automatic camera detection** — scans and tests all V4L2 devices on startup
- ⚙️ **JSON-based config** — all calibration exported to `config.json` for reproducibility

---

## Detection Behaviors

| Behavior | Detection Method | Configurable |
|---|---|---|
| **Intrusion** | Any keypoint inside the main zone for N seconds | Timer (s) |
| **Climbing / Jumping** | Any keypoint in the elevated climbing zone | Timer (s) |
| **Gate Tampering** | Wrist keypoints (joints 9/10) inside gate latch zone | Timer (s) |
| **Scouting / Reconnaissance** | Head (nose) repeatedly reversing direction beyond a deadzone | Reversals limit, deadzone (px) |
| **Suspicious Package** | Wrist keypoint drops below knee keypoint for N seconds | Timer (s) |
| **Camera Sabotage** | Average frame brightness falls below threshold for 2+ seconds | Brightness threshold (0–255) |

---

## System Architecture

```
Camera Feed (V4L2)
       │
       ▼
 Preprocess Thread          ← Letterbox resize to model input (640×640)
       │
       ▼
  Hailo Infer Thread        ← Async YOLOv8-pose inference on Hailo-8
       │
       ▼
 Output Queue
       │
       ▼
 SecurityGUI (Tkinter)      ← Pulls frames, runs post-processing callback
       │
       ├── PoseEstPostProcessing   ← Decode + NMS → bboxes, keypoints, scores
       │
       └── custom_post_process_wrapper
               ├── Camera Sabotage check (brightness)
               ├── Zone occupancy checks (per-joint, per-person)
               ├── Behavioral analysis (scouting, package drop)
               ├── OSD overlays (zone rectangles, alert text)
               └── Evidentiary frame save (optional)
```

---

## Requirements

### Hardware
- Raspberry Pi 5 (or compatible SBC) with **Hailo-8** M.2 AI accelerator
- USB or CSI camera (V4L2-compatible)

### Software
- Python 3.10+
- [Hailo Apps](https://github.com/hailo-ai/hailo-apps) — `hailo_apps` Python package
- `hailo_platform` Python SDK

### Python Dependencies

```
opencv-python
numpy
Pillow
```

> All other dependencies (`hailo_platform`, `hailo_apps`) are provided by the Hailo SDK. Install them per [Hailo's official documentation](https://hailo.ai/developer-zone/).

---

## Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/your-username/suspicious-activity-detection.git
   cd suspicious-activity-detection
   ```

2. **Install Python dependencies:**
   ```bash
   pip install opencv-python numpy Pillow
   ```

3. **Ensure the Hailo SDK and `hailo_apps` package are installed** and accessible in your Python environment.

4. **Place your YOLOv8-pose `.hef` model file** in the project directory or note its path for the `--hef-path` argument.

---

## Usage

### Step 1 — Calibrate Detection Zones (first run)

Run the setup/calibration tool to visually define zones and export `config.json`:

```bash
python setup_suspiciousActivity.py
```

- A camera selector dialog will appear. Choose your active camera device.
- Drag the corner handles of each colored zone rectangle to fit your scene.
- Use the dropdown to switch between zone types and tune their parameters.
- Click **Export & Exit** to save `config.json`.

### Step 2 — Launch the Security Monitor

```bash
python suspiciousActivity.py --hef-path /path/to/yolov8pose.hef
```

A camera selector will appear again, followed by the live security dashboard. The system will read zone coordinates and thresholds from `config.json` automatically.

### Optional Arguments

| Argument | Description |
|---|---|
| `--hef-path` | Path to the YOLOv8-pose `.hef` model file |
| `--class-num` | Number of output classes (default: `1`) |
| `--batch-size` | Inference batch size |
| `--show-fps` | Overlay FPS counter on the video feed |
| `--no-display` | Run headless (no GUI window) |
| `--save-output` | Save the annotated output stream to disk |
| `--time-to-run` | Stop automatically after N seconds |

---

## Configuration & Calibration

All settings are stored in `config.json` (auto-generated by `setup_suspiciousActivity.py`):

```json
{
  "global_settings": {
    "save_frames": true,
    "wiener_filter": false
  },
  "zones": {
    "intrusion":  { "x1": 160, "y1": 120, "x2": 480, "y2": 360 },
    "climbing":   { "x1": 160, "y1":   0, "x2": 480, "y2": 120 },
    "gate_latch": { "x1": 288, "y1": 216, "x2": 352, "y2": 264 }
  },
  "parameters": {
    "intrusion_timer":    5.0,
    "climbing_timer":     3.0,
    "gate_timer":         3.0,
    "scouting_deadzone":  20,
    "scouting_reversals": 6,
    "package_timer":      1.5,
    "sabotage_brightness": 50
  }
}
```

If `config.json` is not found at startup, the system falls back to safe defaults.

**Evidentiary frames** (when `save_frames: true`) are saved to `~/Desktop/Security_Alerts/` with filenames in the format:
```
ALERT_<tags>_<YYYYMMDD_HHMMSS>.jpg
```
Example: `ALERT_Intrusion_Climbing_20250528_143205.jpg`

---

## Project Structure

```
suspicious-activity-detection/
│
├── suspiciousActivity.py        # Main entry point — inference pipeline & security GUI
├── setup_suspiciousActivity.py  # Calibration tool — zone drawing & config export
├── pose_estimation_utils.py     # YOLOv8-pose post-processing, NMS, and visualization
├── config.json                  # Auto-generated calibration output (gitignore optional)
└── README.md
```

---

## How It Works

### Pose Estimation Pipeline (`pose_estimation_utils.py`)

`PoseEstPostProcessing` handles the full decoding pipeline from raw Hailo tensor outputs:

1. **Multi-scale decoding** — tensors from the 80×80, 40×40, and 20×20 feature map grids are decoded using DFL (Distribution Focal Loss) regression and anchor-free grid offsets.
2. **Keypoint decoding** — 17 keypoints (COCO format) with visibility scores are decoded from stride-scaled offsets.
3. **NMS** — Non-Maximum Suppression filters overlapping detections using configurable IoU and confidence thresholds.
4. **Coordinate remapping** — bounding boxes and keypoints are mapped back from letterboxed model-input space to original image coordinates.

### Behavioral Analysis (`suspiciousActivity.py`)

The `custom_post_process_wrapper` function runs per-frame after inference:

- For each detected person above confidence threshold, mapped keypoints are checked against zone rectangles.
- **Timer-based alerts** use `time.time()` timestamps to fire only after sustained presence in a zone.
- **Scouting detection** tracks the X-trajectory of the nose joint, counting direction reversals; the counter resets if the subject is stationary for 5 seconds.
- **Package detection** uses kinematic geometry: a wrist joint positioned below the corresponding knee joint indicates a crouching/reaching-down posture.
