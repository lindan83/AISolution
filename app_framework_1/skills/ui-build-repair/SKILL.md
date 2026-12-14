---
name: ui-build-repair
description: Repair real build errors with permission to edit all files inside the generated UI project.
metadata:
  version: "1.1.0"
---

# Project-wide UI build repair

The supplied `projectDir` is the candidate workspace. You may modify, create,
rename or delete any file inside it when needed to repair the actual build errors.
This includes source and binary files, resources, manifests, root/module Gradle,
settings, catalogs, properties, wrapper scripts/JARs and binding reports. File
extensions, existing-file lists, additive-only edits, pinned-version rules and
SDK/plugin setting restrictions do not limit this permission. `allowedPaths` is
an inventory for discovery; it is not a whitelist. `newFileRoots` covers the project.

Trace the real compiler/resolver diagnostics and correct their root causes.
Keep the user's requested UI, navigation technology and integration interfaces
functional. Update usages, source locations and binding reports together when
changing interfaces. Preserve stable page/event identity where possible.
android.permission.INTERNET is a required baseline application permission; retain
it in the main manifest even though business/API integration happens separately.
Existing unconnected UI callbacks are intentional; this task does not request business
integration. Do not delete the application or disable build validation merely to
make the command exit successfully.

Use editor and terminal tools inside projectDir. You may run the supplied build
command to check repairs. Keep edits within the project; do not expose credentials,
upload or deploy. Report external environment/toolchain problems if project edits
cannot resolve them.

Finish with modified paths and unresolved root causes. Worker completion only
means edits are ready. The orchestrator independently builds the candidate and
then the actual target; those build results decide whether the repair is accepted.
