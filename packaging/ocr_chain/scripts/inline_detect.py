# -*- coding: utf-8 -*-
"""Inline formula detection with Pix2Text MFD-1.5 (ONNX, yolov8-style head).

Runs on onnxruntime only (numpy + Pillow), no ultralytics/torch.
Classes in the exported model: 0 = embedding (inline), 1 = isolated (display).
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image

PAD_VALUE = 114
STRIDE = 32
CLASS_NAMES = {0: "embedding", 1: "isolated"}


def letterbox(width, height, imgsz, stride=STRIDE):
    r = min(imgsz / width, imgsz / height)
    new_w, new_h = int(round(width * r)), int(round(height * r))
    pad_w = (-new_w) % stride
    pad_h = (-new_h) % stride
    left, top = pad_w // 2, pad_h // 2
    return r, (new_w, new_h), (left, top), (new_w + pad_w, new_h + pad_h)


def nms(boxes, scores, iou_threshold=0.5):
    if not len(boxes):
        return []
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        union = area_i + area_r - inter
        iou = np.where(union > 0, inter / np.maximum(union, 1e-9), 0.0)
        order = rest[iou <= iou_threshold]
    return keep


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--imgsz", type=int, default=1280)
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.5)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    import onnxruntime as ort

    image = Image.open(args.image).convert("RGB")
    width, height = image.size
    r, new_size, (left, top), (canvas_w, canvas_h) = letterbox(width, height, args.imgsz)

    canvas = np.full((canvas_h, canvas_w, 3), PAD_VALUE, dtype=np.uint8)
    resized = np.asarray(image.resize(new_size, Image.BILINEAR))
    canvas[top:top + new_size[1], left:left + new_size[0]] = resized

    blob = canvas.astype(np.float32) / 255.0
    blob = blob.transpose(2, 0, 1)[None]

    session = ort.InferenceSession(
        args.model,
        providers=["CPUExecutionProvider"],
        sess_options=_session_options(args.threads),
    )
    started = time.perf_counter()
    outputs = session.run(None, {session.get_inputs()[0].name: blob})[0]
    infer_ms = (time.perf_counter() - started) * 1000

    pred = np.asarray(outputs)
    if pred.ndim == 3:
        pred = pred[0]
    if pred.shape[0] < pred.shape[1]:
        pred = pred.T  # (N, 4 + nc)
    if pred.shape[1] != 4 + len(CLASS_NAMES):
        raise SystemExit(f"unexpected output shape: {pred.shape}")

    boxes_xyxy = np.empty((0, 4), dtype=np.float32)
    boxes_scores = np.empty((0,), dtype=np.float32)
    boxes_cls = np.empty((0,), dtype=np.int32)
    for cls_id in range(len(CLASS_NAMES)):
        scores = pred[:, 4 + cls_id]
        mask = scores >= args.conf
        if not mask.any():
            continue
        cxcywh = pred[mask, :4]
        xyxy = np.empty_like(cxcywh)
        xyxy[:, 0] = cxcywh[:, 0] - cxcywh[:, 2] / 2
        xyxy[:, 1] = cxcywh[:, 1] - cxcywh[:, 3] / 2
        xyxy[:, 2] = cxcywh[:, 0] + cxcywh[:, 2] / 2
        xyxy[:, 3] = cxcywh[:, 1] + cxcywh[:, 3] / 2
        boxes_xyxy = np.concatenate([boxes_xyxy, xyxy])
        boxes_scores = np.concatenate([boxes_scores, scores[mask]])
        boxes_cls = np.concatenate([boxes_cls, np.full(mask.sum(), cls_id, dtype=np.int32)])

    keep = nms(boxes_xyxy, boxes_scores, args.iou)
    detections = []
    scale = max(r, 1e-9)
    for idx in keep:
        x1, y1, x2, y2 = boxes_xyxy[idx]
        x1 = (x1 - left) / scale
        y1 = (y1 - top) / scale
        x2 = (x2 - left) / scale
        y2 = (y2 - top) / scale
        x1 = float(np.clip(x1, 0, width))
        y1 = float(np.clip(y1, 0, height))
        x2 = float(np.clip(x2, 0, width))
        y2 = float(np.clip(y2, 0, height))
        if x2 <= x1 or y2 <= y1:
            continue
        detections.append(
            {
                "type": CLASS_NAMES[int(boxes_cls[idx])],
                "score": round(float(boxes_scores[idx]), 4),
                "box": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
            }
        )

    detections.sort(key=lambda item: (item["box"][1], item["box"][0]))
    payload = {
        "image": str(args.image),
        "image_size": [width, height],
        "imgsz": args.imgsz,
        "conf": args.conf,
        "infer_ms": round(infer_ms, 1),
        "detections": detections,
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"detect_ms": payload["infer_ms"], "count": len(detections)}))
    return 0


def _session_options(threads: int):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, threads)
    options.inter_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return options


if __name__ == "__main__":
    raise SystemExit(main())