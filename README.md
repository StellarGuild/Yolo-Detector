# Offline YOLO desktop app

Run YOLO26 or YOLO11 on a local image, video, or webcam feed using your CPU. The app loads model weights from disk and processes media offline.

## Set up once while online

From this directory in PowerShell, with Python 3.12 installed, run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

$models = foreach ($size in 'n','s','m','l','x') {
    foreach ($suffix in '','-seg','-sem','-depth','-cls','-pose','-obb','-ocr') {
        "yolo26$size$suffix"
    }
}
$modelDir = New-Item -ItemType Directory -Force -Path ".\models\yolo26"
foreach ($model in $models) {
    $target = Join-Path $modelDir.FullName "$model.pt"
    if (Test-Path -LiteralPath $target -PathType Leaf) { continue }
    curl.exe --fail --location --output "$target.download" "https://github.com/ultralytics/assets/releases/download/v8.4.0/$model.pt"
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $model" }
    Move-Item -LiteralPath "$target.download" -Destination $target
}
```

Keep YOLO26 checkpoints in `models/yolo26/` and YOLO11 checkpoints in `models/yolo11/`, relative to `app.py`. Reselect a function to refresh the list of compatible files.

## Open the desktop app

```powershell
.\.venv\Scripts\python.exe app.py
```

Choose a **Function** and a **Model**. Select **Image**, **Video**, or **Camera**, pick a file or camera, and click **Start**. Click **Refresh cameras** after connecting or disconnecting a webcam. Click **Stop** to end a video or camera session.

For **Object detection** or **Object tracking**, click **Objects · All** to choose classes such as person, book, or truck. Click one or more names, then **Apply**. The list comes from the selected checkpoint. **All objects** clears its filter. Selections are remembered per checkpoint while the app is open.

| Function | What the results panel shows |
|---|---|
| Object detection | Bounding boxes, labels, confidence scores, and counts |
| Instance segmentation | A separate mask for each detected object |
| Semantic segmentation | A color overlay and pixel classes |
| Depth estimation | A depth map and the estimated distance at the center |
| Image classification | The five most likely labels and their confidence scores |
| Pose estimation | Detected keypoints and skeletons |
| Oriented boxes | Rotated bounding boxes |
| Text recognition (OCR) | Text regions and readable text |
| Object tracking | Object IDs across video or camera frames |

Each of the eight model-based functions has five checkpoint sizes: Nano, Small, Medium, Large, and Extra Large. For example, `yolo26s.pt` detects objects, `yolo26s-pose.pt` estimates poses, and `yolo26s-ocr.pt` reads text. Tracking works across video frames using any installed detection, instance segmentation, pose, or oriented-box checkpoint.

## Run from the command line

Use your own image or video path in these commands:

```powershell
.\.venv\Scripts\python.exe detect.py --source ".\photo.jpg"
.\.venv\Scripts\python.exe detect.py --source ".\video.mp4" --conf 0.4
.\.venv\Scripts\python.exe detect.py --camera 0
.\.venv\Scripts\python.exe detect.py --source ".\photo.jpg" --weights ".\models\yolo26\yolo26n-seg.pt"
.\.venv\Scripts\python.exe detect.py --source ".\photo.jpg" --weights ".\models\yolo11\yolo11n.pt"
```

Images and videos are saved with annotations under `runs/detect` or the next numbered run directory. Camera mode displays a live preview. Press **Q** in the preview window or **Ctrl+C** in the terminal to stop. If the wrong camera opens, try `--camera 1`.

Use `--help` for all options. On macOS or Linux, use `./.venv/bin/python` in place of the Windows virtual environment executable.
# Yolo-Detector
