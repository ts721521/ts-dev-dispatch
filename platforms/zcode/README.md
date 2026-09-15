# ZCode platform

The maintained ZCode implementation has one source tree:

- [`skill/mb-dispatch`](skill/mb-dispatch)

`tools/build_zcode_release.py` builds one native ZIP on demand. Generated candidates, duplicated baselines, generic/router packages, and release ZIPs are not checked in for new versions.

`tools/zcode_deploy.py` installs with a same-volume staging directory, one backup, a layout check, and one functional precheck. It does not manage pointers, journals, capability matrices, scheduled tasks, or cross-platform deployment.

The `0.2.0-dev.0` trees remain historical evidence only.
