"""
Live fruit detection test (laptop side).

Install:
    pip install ultralytics opencv-python requests

Run examples:
    # 1) Laptop webcam, pretrained model (detects apple / banana / orange)
    python fruit_live_test.py --source 0

    # 2) ESP32-CAM stream
    python fruit_live_test.py --source http://192.168.1.50:81/stream

    # 3) Your own fine-tuned model + send results to the Raspberry Pi
    python fruit_live_test.py --source http://192.168.1.50:81/stream \
        --model fruits_seg.pt --pi-url http://192.168.1.60:5000/fruit

Keys:
    q = quit
    k = calibrate: put an object of known size in view (--ref-cm), press k
    s = save current frame to disk (useful for collecting training photos)
"""
import argparse
import json
import time

import cv2
import requests
from ultralytics import YOLO


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="0",
                   help="0 for webcam, or ESP32-CAM stream URL")
    p.add_argument("--model", default="yolov8n-seg.pt",
                   help="path to model; default is pretrained COCO")
    p.add_argument("--conf", type=float, default=0.4)
    p.add_argument("--px-per-cm", type=float, default=10.0,
                   help="initial scale; use 'k' key to calibrate")
    p.add_argument("--ref-cm", type=float, default=7.0,
                   help="real SHORT side (cm) of the calibration object")
    p.add_argument("--pi-url", default=None,
                   help="Raspberry Pi endpoint to POST JSON results to")
    p.add_argument("--only", nargs="*", default=None,
                   help="keep only these class names, e.g. --only apple banana orange")
    return p.parse_args()


def open_source(src):
    return cv2.VideoCapture(int(src) if src.isdigit() else src)


def main():
    a = parse_args()
    model = YOLO(a.model)
    cap = open_source(a.source)
    if not cap.isOpened():
        raise SystemExit("Cannot open camera/stream: " + a.source)

    px_per_cm = a.px_per_cm
    last_send = 0.0
    fps, t_prev = 0.0, time.time()
    saved = 0

    while True:
        ok, frame = cap.read()
        if not ok:
            # ESP32 streams drop sometimes: try to reconnect
            cap.release()
            time.sleep(0.5)
            cap = open_source(a.source)
            continue

        r = model(frame, conf=a.conf, verbose=False)[0]
        results, largest = [], None

        if r.masks is not None:
            for mask, cls, conf in zip(r.masks.xy, r.boxes.cls, r.boxes.conf):
                name = model.names[int(cls)]
                if a.only and name not in a.only:
                    continue
                if len(mask) < 5:
                    continue
                pts = mask.astype("float32")
                (cx, cy), (w, h), _ = cv2.minAreaRect(pts)
                short_px, long_px = min(w, h), max(w, h)
                item = {
                    "type": name,
                    "conf": round(float(conf), 2),
                    "w_cm": round(short_px / px_per_cm, 1),
                    "h_cm": round(long_px / px_per_cm, 1),
                    "x": int(cx), "y": int(cy),
                }
                results.append(item)
                if largest is None or short_px > largest[0]:
                    largest = (short_px, item)

                # draw
                cv2.polylines(frame, [pts.astype("int32")], True, (0, 255, 0), 2)
                label = f'{name} {item["conf"]:.2f} | {item["w_cm"]}x{item["h_cm"]} cm'
                cv2.putText(frame, label, (int(cx) - 60, int(cy)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)

        # send to Raspberry Pi (max 5 times/sec)
        if a.pi_url and results and time.time() - last_send > 0.2:
            try:
                requests.post(a.pi_url, json={"fruits": results}, timeout=0.3)
            except requests.RequestException:
                pass
            last_send = time.time()

        # fps
        now = time.time()
        fps = 0.9 * fps + 0.1 * (1.0 / max(now - t_prev, 1e-6))
        t_prev = now
        cv2.putText(frame, f"FPS {fps:.1f} | scale {px_per_cm:.1f} px/cm",
                    (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

        cv2.imshow("fruit test", frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        elif key == ord("k") and largest:
            px_per_cm = largest[0] / a.ref_cm
            print(f"Calibrated: {px_per_cm:.2f} px/cm using {largest[1]['type']}")
        elif key == ord("s"):
            fn = f"frame_{saved:04d}.jpg"
            cv2.imwrite(fn, frame)
            saved += 1
            print("saved", fn)
        if results:
            print(json.dumps(results))

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()