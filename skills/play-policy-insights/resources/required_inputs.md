# Required Inputs

This skill works entirely from local files and never accesses the network.

## Initialization command

```bash
python3 scripts/orchestrator.py init /absolute/path/to/app \
  --play-store-info /absolute/path/to/play_store_info.json
```

Required inputs:

- `app_dir`: absolute path to the Android application source directory.
- `--play-store-info`: absolute path to a local Play Store declaration JSON.

Conditional inputs, required only when they cannot be detected from Gradle or
the Android Manifest:

- `--package-name com.example.app`
- `--target-sdk 35`

Optional display metadata:

- `--app-label "Example App"`

## Play Store JSON

The JSON must match `play_store_info.schema.json`. Copy
`play_store_info.example.json`, then change the App-specific values.

```json
{
  "schema_version": 1,
  "package_name": "com.example.app",
  "is_published": true,
  "title": "Example App",
  "data_safety": {
    "data_collected": [],
    "data_shared": []
  }
}
```

Use `is_published: false` for an unpublished App and keep both Data Safety
arrays empty.
