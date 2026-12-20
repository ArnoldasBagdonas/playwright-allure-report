"""Measure pixel differences at the same browser size. Keep the actual screenshot intact."""
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw


@dataclass
class VisualObservation:
    actual: Path | None = None
    candidate: Path | None = None
    reference: Path | None = None
    actual_size: tuple | None = None
    reference_size: tuple | None = None
    changed_pixels: int | None = None
    difference: Path | None = None


def compare_images(candidate, reference, difference):
    with Image.open(candidate) as image:
        actual = image.convert("RGB")
    observed = VisualObservation(candidate=candidate, reference=reference, actual_size=actual.size)
    if not reference.is_file():
        return observed
    with Image.open(reference) as image:
        previous = image.convert("RGB")
    observed.reference_size = previous.size
    width, height = max(actual.width, previous.width), max(actual.height, previous.height)
    before, after = Image.new("RGB", (width, height)), Image.new("RGB", (width, height))
    before.paste(previous)
    after.paste(actual)
    channels = ImageChops.difference(before, after).split()
    mask = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    if actual.size != previous.size:
        # Even solid black padding outside one image counts as a layout difference.
        shape_before = Image.new("L", (width, height))
        shape_after = shape_before.copy()
        shape_before.paste(255, (0, 0, *previous.size))
        shape_after.paste(255, (0, 0, *actual.size))
        mask = ImageChops.lighter(mask, ImageChops.difference(shape_before, shape_after))
    observed.changed_pixels = width * height - mask.histogram()[0]
    if observed.changed_pixels:
        after.paste((255, 0, 100), mask=mask.point(lambda value: 255 if value else 0))
        after.save(difference)
        observed.difference = difference
    return observed


def write_comparison_image(actual, candidate, rectangles):
    with Image.open(actual) as image:
        normalized = image.convert("RGB")
    draw = ImageDraw.Draw(normalized)
    for left, top, right, bottom in rectangles:
        draw.rectangle((left, top, right - 1, bottom - 1), fill=(120, 120, 120))
    normalized.save(candidate)
