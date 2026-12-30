"""Fork 独立修订号与完整版本号。

上游 bsm/version.py 始终保持与 upstream/main 一致（避免合并冲突）。
每次在本仓库单独发版时递增 FORK_REV；同步到新的上游版本后重置为 1（设为 0 则不追加第 4 段）。
"""
from .version import VERSION as UPSTREAM_VERSION

FORK_REV = 1
APP_VERSION = f"{UPSTREAM_VERSION}.{FORK_REV}" if FORK_REV > 0 else UPSTREAM_VERSION
