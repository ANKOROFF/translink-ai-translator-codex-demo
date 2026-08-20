# ADR-005: SQLite first
Status: accepted. Per-PC SQLite plus artifact store provides transactional local-job checkpoints. ADR-012 adds a separately backed-up SQLite authority for shared approved knowledge only; PostgreSQL remains an operational upgrade, and workstation SQLite files are never synchronized.
