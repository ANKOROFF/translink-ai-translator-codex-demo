# ADR-012: Narrow central approved-knowledge API
Status: accepted for four-translator production MVP.

Local jobs, documents, reviews, caches and artifacts remain in per-workstation SQLite. A separately deployed, narrow API is the authority only for approved terminology and versioned profile/rule/template metadata; approved TM may be added later. Clients keep a versioned read cache for offline work and submit explicit approval commands with compare-and-swap revision checks.

For four users the service may use a single backed-up SQLite repository in the MVP, consistent with the SQLite-first rule; PostgreSQL is an operational upgrade when concurrency, availability or hosting policy requires it. This exception to the single-process topology is justified because Git snapshot distribution cannot provide timely approval, conflict handling or a workable correction loop. It must not grow into remote job/document processing.
