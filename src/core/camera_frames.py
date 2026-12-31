"""Decode one /fetch_images ZIP, validating its manifest before reading pixels."""
import io
import json
import zipfile

import cv2
import numpy as np

from src.core.pipeline_result import OperationError


def decode_camera_bundle(payload, reference):
    """Match exactly one image to its requested bag/split/ns/ID or ordinal."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            report = json.loads(archive.read("export_report.json"))
            images = report.get("images", [])
            if report.get("complete") is not True or len(images) != 1:
                raise ValueError("Camera response must report exactly one complete image")
            image = images[0]
            keys = ("directory", "split", "timestamp_ns", "message_id", "timestamp_ordinal")
            if any(image.get(key) != reference[key] for key in keys if key in reference):
                raise OperationError("missing_identity", "Returned image reference differs from the requested frame")
            filename = image["file"]
            data = archive.read(filename)
            return decode_camera_payload(data, filename)
    except OperationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, cv2.error) as exc:
        raise OperationError("invalid_data", f"Invalid camera frame: {exc}") from exc


def decode_camera_payload(data, filename, metadata=None):
    """Shared pixel path for camera_frames pages and legacy fetch_images ZIPs."""
    try:
        if filename.lower().endswith(".npz"):
            decoded = _decode_raw_image(data, metadata)
        else:
            if metadata:
                signature_ok = (data.startswith(b"\xff\xd8") if metadata["format"] == "jpeg"
                                else data.startswith(b"\x89PNG\r\n\x1a\n"))
                if not signature_ok:
                    raise ValueError("Compressed signature differs from format metadata")
            decoded = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if decoded is None or not decoded.size:
                if filename.lower().endswith(".bin"):
                    raise OperationError("unsupported_encoding", "Compressed camera payload is not a supported JPEG/PNG image")
                raise ValueError("Could not decode compressed image")
            if decoded.dtype == np.uint16:
                decoded = (decoded.astype(np.uint32) // 257).astype(np.uint8)
            if decoded.ndim == 3:
                decoded = cv2.cvtColor(decoded, cv2.COLOR_BGRA2RGBA if decoded.shape[2] == 4 else cv2.COLOR_BGR2RGB)
        if metadata and decoded.shape[:2] != (metadata["height"], metadata["width"]):
            raise ValueError("Decoded dimensions differ from manifest")
        return decoded
    except OperationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, cv2.error) as exc:
        raise OperationError("invalid_data", f"Invalid camera frame: {exc}") from exc


def _decode_raw_image(payload, metadata=None):
    """Honor ROS encoding, row padding and endianness; never unpickle NPZ data."""
    with np.load(io.BytesIO(payload), allow_pickle=False) as fields:
        height, width, step = (int(fields[key].item()) for key in ("height", "width", "step"))
        wire_encoding = str(fields["encoding"].item())
        encoding = wire_encoding.lower()
        bigendian = int(fields["is_bigendian"].item())
        data = fields["data"]
        if data.dtype != np.uint8 or data.ndim != 1:
            raise ValueError("Raw Image data must be a one-dimensional uint8 array")
        raw = data.tobytes()
    if metadata and any(actual != metadata[key] for key, actual in (
            ("width", width), ("height", height), ("step", step),
            ("encoding", wire_encoding), ("is_bigendian", bool(bigendian)))):
        raise ValueError("Raw Image metadata differs from manifest")
    layouts = {"rgb8": (3, 1), "bgr8": (3, 1), "rgba8": (4, 1), "bgra8": (4, 1),
               "mono8": (1, 1), "8uc1": (1, 1), "mono16": (1, 2), "16uc1": (1, 2)}
    bayer = encoding.startswith("bayer_") and encoding.endswith("8")
    if encoding not in layouts and not bayer:
        raise OperationError("unsupported_encoding", f"Camera viewer does not support raw encoding {encoding}")
    channels, size = layouts.get(encoding, (1, 1))
    if bigendian not in (0, 1) or height <= 0 or width <= 0 or step < width*channels*size or len(raw) != height*step:
        raise ValueError("Raw Image dimensions/stride do not match its buffer")
    dtype = np.dtype((">" if bigendian else "<") + ("u2" if size == 2 else "u1"))
    pixels = np.ndarray((height, width, channels), dtype=dtype, buffer=raw,
                        strides=(step, channels*size, size)).copy()
    if channels == 1:
        pixels = pixels[:, :, 0]
    if size == 2:
        # Fixed full-range conversion, not frame-by-frame brightness guessing.
        pixels = (pixels.astype(np.uint32) // 257).astype(np.uint8)
    if bayer:
        codes = {"bayer_rggb8": cv2.COLOR_BayerRGGB2RGB, "bayer_bggr8": cv2.COLOR_BayerBGGR2RGB,
                 "bayer_grbg8": cv2.COLOR_BayerGRBG2RGB, "bayer_gbrg8": cv2.COLOR_BayerGBRG2RGB}
        if encoding not in codes:
            raise OperationError("unsupported_encoding", f"Unsupported Bayer encoding {encoding}")
        return cv2.cvtColor(pixels, codes[encoding])
    if encoding in ("bgr8", "bgra8"):
        return pixels[:, :, [2, 1, 0, 3] if channels == 4 else [2, 1, 0]]
    return pixels
