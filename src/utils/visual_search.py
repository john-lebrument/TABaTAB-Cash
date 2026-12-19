"""Local perceptual image matching, including scaled, mirrored and cropped variants."""
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps
from PyQt6.QtCore import QObject, QRunnable, pyqtSignal

from src.utils.file_ops import is_image_file


@dataclass(frozen=True)
class Fingerprint:
    edges: int
    tones: bytes
    colors: bytes


def fingerprint(image):
    gray = ImageOps.autocontrast(image.convert('L'))
    horizontal = gray.resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    vertical = gray.resize((8, 9), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (horizontal[y * 9 + x] > horizontal[y * 9 + x + 1])
            bits = (bits << 1) | (vertical[y * 8 + x] > vertical[(y + 1) * 8 + x])
    return Fingerprint(bits, gray.resize((8, 8), Image.Resampling.LANCZOS).tobytes(),
                       image.resize((4, 4), Image.Resampling.LANCZOS).tobytes())


def image_fingerprints(path):
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert('RGBA')
        image.thumbnail((256, 256), Image.Resampling.LANCZOS)
    background = Image.new('RGBA', image.size, 'white')
    image = Image.alpha_composite(background, image).convert('RGB')
    width, height = image.size
    normal = fingerprint(image)
    variants = [fingerprint(ImageOps.mirror(image))]
    # Compare the full reference against common crops in either direction.
    boxes = set()
    for fraction in (0.75, 0.5):
        # Also compare crops that change the aspect ratio, such as a square
        # portrait cropped from a horizontal image.
        for fx, fy in ((fraction, fraction), (fraction, 1), (1, fraction)):
            crop_width, crop_height = max(1, round(width * fx)), max(1, round(height * fy))
            for x, y in ((0, 0), (1, 0), (0, 1), (1, 1), (0.5, 0.5)):
                left = round((width - crop_width) * x)
                top = round((height - crop_height) * y)
                boxes.add((left, top, left + crop_width, top + crop_height))
    for box in boxes:
        crop = image.crop(box)
        variants.extend((fingerprint(crop), fingerprint(ImageOps.mirror(crop))))
    return normal, variants


def compare(first, second):
    edges = (first.edges ^ second.edges).bit_count() / 128
    tones = sum(abs(a - b) for a, b in zip(first.tones, second.tones)) / (64 * 255)
    colors = sum(abs(a - b) for a, b in zip(first.colors, second.colors)) / (48 * 255)
    return round(max(0, 100 - 100 * (0.45 * edges + 0.25 * min(1, tones * 1.8) + 0.30 * colors)))


def similarity(reference, candidate):
    first, first_variants = reference
    second, second_variants = candidate
    direct = compare(first, second)
    if direct == 100:
        return direct
    return max(direct, *(compare(first, variant) for variant in second_variants),
               *(compare(second, variant) for variant in first_variants))


def search_images(reference_path, roots, recursive, minimum, cancelled=lambda: False, progress=lambda count, matches: None):
    reference_path = Path(reference_path).resolve()
    reference = image_fingerprints(reference_path)
    results, errors, visited = {}, [], set()
    count = 0

    def report(error):
        errors.append(str(error))

    for root in roots:
        for folder, dirs, names in os.walk(root, followlinks=False, onerror=report):
            if cancelled():
                return results, errors
            dirs[:] = [name for name in dirs if recursive and not (Path(folder) / name).is_junction()
                       and not (Path(folder) / name).is_symlink()]
            for name in names:
                if cancelled():
                    return results, errors
                path = Path(folder) / name
                if not is_image_file(path) or path.is_symlink():
                    continue
                try:
                    resolved = path.resolve()
                    if resolved == reference_path or resolved in visited:
                        continue
                    visited.add(resolved)
                    score = similarity(reference, image_fingerprints(path))
                    if score >= minimum:
                        results[str(resolved)] = score
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    report(f'{path} : {error}')
                count += 1
                if count % 25 == 0:
                    progress(count, len(results))
    progress(count, len(results))
    return results, errors


class VisualSearchSignals(QObject):
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(object, bool, object)


class VisualSearch(QRunnable):
    def __init__(self, path, roots, recursive, minimum):
        super().__init__()
        self.path, self.roots = path, roots
        self.recursive, self.minimum = recursive, minimum
        self.cancelled = threading.Event()
        self.signals = VisualSearchSignals()

    def run(self):
        try:
            results, errors = search_images(self.path, self.roots, self.recursive, self.minimum,
                                            self.cancelled.is_set, self.signals.progress.emit)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            results, errors = {}, [str(error)]
        self.signals.finished.emit(results, self.cancelled.is_set(), errors)
