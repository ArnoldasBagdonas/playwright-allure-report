from PIL import Image

from scripts.harness.visual import compare_images, write_comparison_image


def test_changed_pixel_remains_visible_with_a_full_page_diff(tmp_path):
    # Arrange a single pixel change, outside the dynamic clock's rectangle.
    baseline = tmp_path / "baseline.png"
    actual = tmp_path / "actual.png"
    diff = tmp_path / "diff.png"
    image = Image.new("RGB", (72, 48), "white")
    image.save(baseline)
    image.putpixel((49, 17), (0, 0, 0))
    image.save(actual)

    # Act. Measure differences without changing the saved images.
    comparison = compare_images(actual, baseline, diff)

    # Assert which pixel changed and that surrounding page context is retained.
    assert comparison.changed_pixels == 1
    assert comparison.actual_size == (72, 48)
    assert comparison.reference_size == (72, 48)
    with Image.open(diff) as highlighted:
        assert highlighted.getpixel((49, 17)) == (255, 0, 100)
        assert highlighted.getpixel((0, 0)) == (255, 255, 255)


def test_missing_reference_and_changed_page_dimensions_remain_distinguishable(tmp_path):
    actual = tmp_path / "actual.png"
    golden = tmp_path / "golden.png"
    difference = tmp_path / "diff.png"
    Image.new("RGB", (10, 10)).save(actual)

    missing = compare_images(actual, golden, difference)
    assert missing.reference_size is None
    assert missing.changed_pixels is None
    assert not golden.exists()

    Image.new("RGB", (10, 8)).save(golden)
    resized = compare_images(actual, golden, difference)
    assert resized.reference_size == (10, 8)
    assert resized.actual_size == (10, 10)
    assert resized.changed_pixels == 20


def test_masks_apply_only_to_comparison_inputs(tmp_path):
    actual = tmp_path / "actual.png"
    candidate = tmp_path / "candidate.png"
    Image.new("RGB", (10, 10), "white").save(actual)
    original_bytes = actual.read_bytes()

    write_comparison_image(actual, candidate, [(2, 1, 5, 6)])
    same = compare_images(candidate, candidate, tmp_path / "diff.png")

    assert actual.read_bytes() == original_bytes
    assert same.changed_pixels == 0
    assert same.difference is None
    with Image.open(candidate) as masked:
        assert masked.getpixel((2, 1)) == (120, 120, 120)
        assert masked.getpixel((5, 6)) == (255, 255, 255)
