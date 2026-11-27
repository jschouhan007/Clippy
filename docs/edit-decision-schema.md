# Edit Decision List (EDL) Schema Specification

> Engine-independent representation of editing decisions (Master Plan v2 §8.5).

```json
{
  "schema_version": "0.1.0",
  "version": 1,
  "source_hash": "a1b2c3d4...",
  "aspect_ratio": "9:16",
  "width": 1080,
  "height": 1920,
  "clips": [
    {
      "clip_id": "clip_01_a9f8",
      "in_point": 14.25,
      "out_point": 48.60,
      "crop_strategy": "center",
      "crop_box": {
        "x": 420,
        "y": 0,
        "width": 1080,
        "height": 1920
      },
      "caption_style_ref": "default",
      "caption_file": "clip_01.ass"
    }
  ]
}
```

## Field Constraints
- `schema_version`: String matching current `SCHEMA_VERSION`.
- `in_point`: Seconds from source start (>= 0.0).
- `out_point`: Seconds from source start (> in_point, <= media duration + tolerance).
- `crop_strategy`: `center`, `pad`, or `auto`.
- `width` / `height`: Must be positive even integers (required for `yuv420p` pixel format).
