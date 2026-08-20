# ADR-001: Modular monolith
Status: accepted with ADR-012 exception. All document/job processing remains one local modular monolith; it is not decomposed into services and needs no broker. The only separate MVP boundary is the narrow organization-wide approved-knowledge authority justified in ADR-012; it never processes customer documents or local jobs.
