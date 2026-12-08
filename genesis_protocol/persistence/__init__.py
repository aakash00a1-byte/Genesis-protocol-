"""Durable data for a Space that forgets everything on restart.

A Hugging Face Space container has an ephemeral disk: `genesis.db`,
`data/gluten_memory.db` and the task/audit files vanish the moment the Space
restarts. Code lives on GitHub, so code is safe; the *state* is not.

This package mirrors that state into a private dataset repo the owner already
owns, which costs nothing and needs no new service. It is deliberately
fail-open for the app and fail-closed for the data: a sync problem is reported
and never raises into a request, and a restore never overwrites a file that
already exists locally.
"""

from genesis_protocol.persistence.hf_data_sync import (
    DEFAULT_FILES,
    DataSync,
    DataSyncStatus,
    HFTransport,
    from_env,
)

__all__ = ["DEFAULT_FILES", "DataSync", "DataSyncStatus", "HFTransport", "from_env"]
