"""Render normalized detection boxes without any model or inference dependency."""

def _label_top(plates, left, width, height, image_height, y1, y2):
    """Stack nearby labels above the waterline, using lower rows at the image edge."""
    above = range(y1 - height, -1, -(height + 3))
    below = range(y2 + 2, image_height - height + 1, height + 3)
    for top in (*above, *below):
        if all(left + width <= x or left >= right or top + height <= y or top >= bottom
               for x, y, right, bottom in plates):
            return top
    return min(max(0, y1), image_height - height)


def draw_detections(pixels, detections):
    """Paint final RGB annotations, including labels above dense LiDAR overlays."""
    import cv2
    import numpy as np
    image = pixels.copy()
    height, width = image.shape[:2]
    for item in detections:
        x1, y1, x2, y2 = np.rint(item['xyxy']).astype(int)
        cv2.rectangle(image, (x1, y1), (x2, y2), (25, 210, 90), 2)
    # Labels go last so another object's rectangle cannot obscure their text.
    font, scale, padding = cv2.FONT_HERSHEY_SIMPLEX, .45, 3
    plates = []
    for item in detections:
        name, score = item['class_name'], f" {item['confidence']:.2f}"
        text = name + score
        def measure(value):
            return cv2.getTextSize(value, font, scale, 1)
        while name and measure(text)[0][0] + 2 * padding > width:
            name = name[:-1]
            text = (name + '...' if name else '') + score
        (text_width, text_height), baseline = measure(text)
        plate_width = text_width + 2 * padding
        plate_height = text_height + baseline + 2 * padding
        if plate_width > width or plate_height > height:
            continue  # Tiny thumbnails retain the box and full detection metadata.
        x1, y1, _, y2 = np.rint(item['xyxy']).astype(int)
        left = min(max(0, x1), width - plate_width)
        top = _label_top(plates, left, plate_width, plate_height, height, y1, y2)
        plates.append((left, top, left + plate_width, top + plate_height))
        region = image[top:top + plate_height, left:left + plate_width]
        cv2.addWeighted(region, .28, np.full_like(region, 255), .72, 0, dst=region)
        cv2.putText(image, text, (left + padding, top + padding + text_height),
                    font, scale, (20, 20, 20), 1, cv2.LINE_AA)
    return image
