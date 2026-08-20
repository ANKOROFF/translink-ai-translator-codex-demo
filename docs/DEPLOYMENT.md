# Windows deployment

## Local application

The simplest pilot package is a signed per-user installer containing a **PyInstaller one-folder** Python/FastAPI runtime, launcher, server-rendered/static HTML/CSS with small bundled JavaScript, and migrations. One-folder is preferred over one-file self-extraction for predictable startup, antivirus behavior and diagnosable assets. Nuitka is an optimization fallback only if measured packaging/startup/security-signing issues justify it. No installed Python/Node, terminal, Docker or Git is required.

The launcher enforces one instance per user, obtains an available localhost port, passes an unguessable session token, starts the backend as a normal user process, waits for health, and opens the browser at `127.0.0.1`. It is not a Windows Service: a service complicates credentials, browser interaction, updates and per-user data without benefiting four desktop users. The backend binds loopback only and shuts down with the launcher/idle policy.

Application binaries use the standard per-user install location. Database/artifacts/work/logs use `%LOCALAPPDATA%\TranslinkAI\data` as specified in `PERSISTENCE.md`; exported deliverables use a user-selected project folder. Logs rotate and redact secrets/client content. API keys live in Credential Manager. Uninstall separately asks about application data and never removes external exports.

The primary UI has four states: **New Job**, **Processing**, **Review exceptions**, **Result**. Glossary is a job type. Knowledge/profile/template administration and settings are secondary. This does not require a React SPA for the pilot; a compiled static frontend can be introduced later if interaction complexity is demonstrated without changing the local API boundary.

## Updates

A custom atomic updater with swap/health rollback is disproportionate for the first commercial pilot. Pilot releases use a signed installer upgrade that preserves data and runs pre-upgrade backup/migration checks. The application checks a signed HTTPS version manifest, presents release/security information, downloads/verifies the signed installer and launches a one-click upgrade after user consent. Users do not use Git or a terminal. Keep the previous installer/recovery instructions and block startup after a failed migration rather than opening a newer binary on an incompatible database.

Before broad production rollout, add staged channels, administrative policy and measured rollback needs. Only then decide whether to implement an atomic background updater; signature/hash verification, migration backup and post-upgrade health check remain mandatory. Git is never an end-user updater.

## Central knowledge service

The narrow service in ADR-012 is deployed and operated separately from desktop packages. It requires authenticated HTTPS, backup/restore monitoring and a stable URL; Docker is not required by this architecture. Hosting owner, identity mechanism, region/data policy and support responsibility are business gates before four-user shared launch. Local translation remains usable from a recorded cached snapshot during outage.
