import argparse
import os
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
MODELS_DIR = PROJECT_DIR / "models"
DEFAULT_WEIGHTS = MODELS_DIR / "yolo26" / "yolo26n.pt"
IMAGE_SUFFIXES = {".bmp", ".jpeg", ".jpg", ".png", ".webp"}
VIDEO_SUFFIXES = {".avi", ".mkv", ".mov", ".mp4", ".webm"}


def load_model(weights: Path = DEFAULT_WEIGHTS):
    weights = weights.expanduser().resolve()
    if not weights.is_file() or weights.suffix.lower() != ".pt":
        raise FileNotFoundError(f"Missing local .pt weights at {weights}. See README.md for the model download.")

    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_CONFIG_DIR"] = str(PROJECT_DIR / ".ultralytics")
    from ultralytics import YOLO

    return YOLO(str(weights))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local YOLO models offline.")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--source", type=Path, help="Local image or video file")
    inputs.add_argument("--camera", type=int, help="Webcam index, typically 0")
    parser.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS, help="Local YOLO .pt file")
    parser.add_argument("--conf", type=float, default=0.25, help="Minimum confidence, from 0 to 1")
    parser.add_argument("--device", default="cpu", help="Inference device, such as cpu or 0 for CUDA")
    parser.add_argument("--output", type=Path, default=PROJECT_DIR / "runs", help="Output directory")
    args = parser.parse_args()

    if not 0 <= args.conf <= 1:
        parser.error("--conf must be between 0 and 1.")
    if args.camera is not None and args.camera < 0:
        parser.error("--camera must be a nonnegative index.")
    if args.source is not None:
        args.source = args.source.expanduser().resolve()
        if not args.source.is_file() or args.source.suffix.lower() not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
            parser.error("--source must point to an existing local image or video.")

    try:
        model = load_model(args.weights)
    except FileNotFoundError as error:
        parser.error(str(error))
    except ModuleNotFoundError as error:
        if error.name != "ultralytics":
            raise
        parser.error("Ultralytics is missing. Install the packages in requirements.txt first.")

    common = {"conf": args.conf, "device": args.device}

    if args.camera is not None:
        print("Press Q in the preview window or Ctrl+C in the terminal to stop.", flush=True)
        try:
            for _ in model.predict(source=str(args.camera), stream=True, show=True, verbose=False, **common):
                pass
        except KeyboardInterrupt:
            print("\nCamera stopped.")
        return

    results = model.predict(
        source=str(args.source),
        stream=True,
        save=True,
        project=str(args.output.expanduser().resolve()),
        name="detect",
        exist_ok=False,
        **common,
    )
    frame_count = 0
    output_dir = None
    for result in results:
        frame_count += 1
        output_dir = result.save_dir

    if frame_count == 0:
        parser.exit(1, "No frames could be read from the source.\n")
    print(f"Processed {frame_count} frame(s). Annotated output: {output_dir}")


if __name__ == "__main__":
    main()
