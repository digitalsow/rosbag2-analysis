---
translation_of: docs/development/versioning.md
translation_source_sha256: 3d1ef4f46e456e811861960a896343deb38f3f21803d27efe4d8063e1fa4f8d7
---

# Versioning and compatibility {#versionierung-und-kompatibilitat}

`VERSION` in the repository root is the authoritative module version. It is
independent of payload schemas such as CameraManifest 1.0
or `post_processing_result_v1`. The first numbered baseline is **0.1.0**.


| db3_rest_api | post_processing_raw_data | Status / basis |
| --- | --- | --- |
| 0.1.2 | 0.2.0 | Offline Flask, SQLite and MCAP checks cover images and ordered point clouds including empty frames. Native deployment remains unverified. |
| 0.1.1 | 0.2.0 | Shared HTTP contracts, real headless workers and browser fixtures checked; native target-host acceptance outstanding (20.11.2026). |
| 0.1.1 | 0.1.1 | Shared offline contract and DB3/MCAP fixture tests passed (20.11.2026); main candidate, no native acceptance or publication. |
| 0.1.0 | 0.1.0 | Compatible; user confirmation on 20.11.2026 for the current standalone modules. No native acceptance. |

Machine-readable evidence: [compatibility.json](../../compatibility.json).
The baseline revisions `476ef66` (API) and `cb0b1a5` (client) identify the sources
incorporated before version files were introduced. Unlisted combinations remain
**untested**; matching version numbers alone are not evidence of compatibility.
The entries retain their historical validity.

## Bump a version {#eine-version-erhohen}

The repositories increment `MAJOR.MINOR.PATCH` independently. Bump exactly once
for a coherent delivered change set: Patch for compatible fixes, Minor for new
compatible capabilities, Major for incompatible HTTP/configuration/result
contracts. During 0.x, also explicitly identify new incompatible contracts in
the changelog. Do not reset or reuse numbers, or bump for individual interim
commits.

From the repository root:

```bash
python scripts/bump_version.py --part patch
```

`minor` and `major` reset subsequent fields to zero. The helper changes only
`VERSION`, creates neither a commit nor a tag, and records no new compatibility
claim. Afterwards, update version information in the README and
[CHANGELOG.md](../../CHANGELOG.md), check the required items and contract changes,
and add only substantiated combinations to `compatibility.json` in both
repositories. Update this page's table accordingly. Report source and host
checks separately.

The API reports its version at `GET /health` in addition to `status: ok`;
when changing the API version, also update `docs/openapi.json` (`info.version`)
and run `python scripts/build_api_docs.py`. The client reports its version
with `python scripts/main.py --version` without HTTP access and as
`client_version` in the JSON result. A new checkout version does not update a
running API process. There is no automatic version negotiation.
