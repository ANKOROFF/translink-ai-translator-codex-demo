"""The deliberately small, versioned SQLite schema for local execution state."""

SCHEMA_VERSION = 8

DDL = """
CREATE TABLE schema_info (version INTEGER NOT NULL);
CREATE TABLE artifacts (
  artifact_id TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  content_sha256 TEXT NOT NULL UNIQUE,
  byte_size INTEGER NOT NULL,
  detected_format TEXT,
  storage_path TEXT NOT NULL,
  original_filename TEXT NOT NULL,
  parent_artifact_id TEXT REFERENCES artifacts(artifact_id),
  created_at TEXT NOT NULL
);
CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY,
  workflow_type TEXT NOT NULL,
  state TEXT NOT NULL,
  source_language TEXT NOT NULL,
  target_language TEXT NOT NULL,
  profile_fingerprint TEXT NOT NULL,
  source_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  output_artifact_id TEXT REFERENCES artifacts(artifact_id),
  correlation_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT,
  failure_code TEXT,
  project_id TEXT,
  client_id TEXT,
  domain TEXT
);
CREATE TABLE units (
  unit_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  adapter_external_id TEXT NOT NULL,
  unit_fingerprint TEXT NOT NULL,
  source_fingerprint TEXT NOT NULL,
  order_index INTEGER NOT NULL,
  state TEXT NOT NULL,
  active_result_id TEXT,
  execution_owner TEXT,
  updated_at TEXT NOT NULL,
  UNIQUE(job_id, order_index),
  UNIQUE(job_id, adapter_external_id)
);
CREATE TABLE results (
  result_id TEXT PRIMARY KEY,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE,
  execution_fingerprint TEXT NOT NULL,
  target_json TEXT NOT NULL,
  result_state TEXT NOT NULL,
  result_origin TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(unit_id, execution_fingerprint)
);
CREATE TABLE attempts (
  attempt_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE,
  attempt_number INTEGER NOT NULL,
  execution_fingerprint TEXT NOT NULL,
  state TEXT NOT NULL,
  session_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  error_code TEXT,
  error_detail_redacted TEXT,
  UNIQUE(unit_id, attempt_number)
);
CREATE TABLE job_artifacts (
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  created_at TEXT NOT NULL,
  PRIMARY KEY(job_id, role)
);
CREATE TABLE job_events (
  event_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_units_job_state ON units(job_id, state, order_index);
CREATE INDEX idx_results_unit_fingerprint ON results(unit_id, execution_fingerprint);
CREATE INDEX idx_attempts_unit ON attempts(unit_id, attempt_number);
CREATE TABLE batches (
  batch_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  batch_fingerprint TEXT NOT NULL,
  execution_fingerprint TEXT NOT NULL,
  route_id TEXT NOT NULL,
  route_revision TEXT NOT NULL,
  state TEXT NOT NULL,
  terminology_fingerprint TEXT NOT NULL DEFAULT '',
  effective_term_ids_json TEXT NOT NULL DEFAULT '[]',
  prompt_revision TEXT NOT NULL DEFAULT 'translation_prompt_v1',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(job_id, ordinal), UNIQUE(job_id, batch_fingerprint)
);
CREATE TABLE batch_units (
  batch_id TEXT NOT NULL REFERENCES batches(batch_id) ON DELETE CASCADE,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  PRIMARY KEY(batch_id, unit_id), UNIQUE(batch_id, ordinal)
);
CREATE TABLE batch_attempts (
  batch_attempt_id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL REFERENCES batches(batch_id) ON DELETE CASCADE,
  attempt_number INTEGER NOT NULL,
  route_id TEXT NOT NULL,
  route_revision TEXT NOT NULL,
  state TEXT NOT NULL,
  session_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  error_code TEXT,
  error_detail_redacted TEXT,
  UNIQUE(batch_id, attempt_number)
);
CREATE TABLE usage_records (
  usage_id TEXT PRIMARY KEY,
  batch_attempt_id TEXT NOT NULL REFERENCES batch_attempts(batch_attempt_id) ON DELETE CASCADE,
  provider_id TEXT NOT NULL,
  route_id TEXT NOT NULL,
  input_units INTEGER NOT NULL,
  output_units INTEGER NOT NULL,
  estimated_input_tokens INTEGER NOT NULL,
  estimated_output_tokens INTEGER NOT NULL,
  reported_input_tokens INTEGER,
  reported_output_tokens INTEGER,
  estimated_cost REAL NOT NULL,
  actual_cost REAL,
  currency TEXT NOT NULL,
  pricing_revision TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_batches_job_state ON batches(job_id, state, ordinal);
CREATE INDEX idx_batch_attempts_batch ON batch_attempts(batch_id, attempt_number);
CREATE TABLE terminology_entries (
  term_id TEXT PRIMARY KEY, source_language TEXT NOT NULL, target_language TEXT NOT NULL,
  source_term TEXT NOT NULL, approved_target TEXT NOT NULL, scope TEXT NOT NULL,
  scope_id TEXT, domain TEXT, status TEXT NOT NULL, case_policy TEXT NOT NULL,
  match_policy TEXT NOT NULL, notes TEXT NOT NULL, revision INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE terminology_history (
  history_id TEXT PRIMARY KEY, term_id TEXT NOT NULL, revision INTEGER NOT NULL,
  payload_json TEXT NOT NULL, changed_at TEXT NOT NULL
);
CREATE INDEX idx_terms_lookup ON terminology_entries(source_language,target_language,status,scope,scope_id);
CREATE TABLE qa_findings (
  finding_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  batch_id TEXT REFERENCES batches(batch_id) ON DELETE CASCADE,
  unit_id TEXT REFERENCES units(unit_id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  severity TEXT NOT NULL,
  detail_redacted TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_qa_findings_job ON qa_findings(job_id, batch_id, unit_id);
CREATE TABLE job_glossaries (
  job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  mandatory_fingerprint TEXT NOT NULL,
  artifact_id TEXT REFERENCES artifacts(artifact_id),
  prepared_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE job_glossary_terms (
  job_term_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES job_glossaries(job_id) ON DELETE CASCADE,
  merge_key TEXT NOT NULL,
  normalized_source TEXT NOT NULL,
  source_term TEXT NOT NULL,
  target_term TEXT NOT NULL,
  source_language TEXT NOT NULL,
  target_language TEXT NOT NULL,
  status TEXT NOT NULL,
  origin TEXT NOT NULL,
  scope TEXT NOT NULL,
  domain TEXT,
  occurrence_count INTEGER NOT NULL,
  source_file TEXT,
  source_location TEXT,
  source_context TEXT,
  confidence REAL,
  reason TEXT NOT NULL,
  notes TEXT NOT NULL,
  termbase_term_id TEXT,
  actor TEXT NOT NULL,
  revision INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(job_id, merge_key)
);
CREATE TABLE job_glossary_occurrences (
  job_term_id TEXT NOT NULL REFERENCES job_glossary_terms(job_term_id) ON DELETE CASCADE,
  source_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  source_file TEXT NOT NULL,
  source_location TEXT NOT NULL,
  source_context TEXT NOT NULL,
  occurrence_count INTEGER NOT NULL,
  PRIMARY KEY(job_term_id, source_artifact_id, source_location)
);
CREATE TABLE job_glossary_history (
  history_id TEXT PRIMARY KEY,
  job_term_id TEXT NOT NULL REFERENCES job_glossary_terms(job_term_id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  action TEXT NOT NULL,
  actor TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE job_glossary_findings (
  finding_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES job_glossaries(job_id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  normalized_source TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(job_id, code, normalized_source, detail)
);
CREATE INDEX idx_job_terms_job_source ON job_glossary_terms(job_id, normalized_source, status);
CREATE INDEX idx_job_occurrences_source ON job_glossary_occurrences(source_artifact_id);
CREATE TABLE conversations (
  conversation_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE conversation_messages (
  message_id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  job_id TEXT REFERENCES jobs(job_id),
  created_at TEXT NOT NULL
);
CREATE TABLE conversation_attachments (
  attachment_id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  filename TEXT NOT NULL,
  attachment_kind TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_messages_conversation ON conversation_messages(conversation_id, created_at);
CREATE TABLE review_items (
  review_item_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE,
  candidate_json TEXT NOT NULL,
  execution_fingerprint TEXT NOT NULL,
  findings_json TEXT NOT NULL,
  status TEXT NOT NULL,
  decision TEXT,
  actor TEXT,
  decided_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_review_items_job ON review_items(job_id, status, created_at);
"""

V2_DDL = """
CREATE TABLE batches (
  batch_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL, batch_fingerprint TEXT NOT NULL, execution_fingerprint TEXT NOT NULL,
  route_id TEXT NOT NULL, route_revision TEXT NOT NULL, state TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(job_id, ordinal), UNIQUE(job_id, batch_fingerprint)
);
CREATE TABLE batch_units (
  batch_id TEXT NOT NULL REFERENCES batches(batch_id) ON DELETE CASCADE,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE, ordinal INTEGER NOT NULL,
  PRIMARY KEY(batch_id, unit_id), UNIQUE(batch_id, ordinal)
);
CREATE TABLE batch_attempts (
  batch_attempt_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(batch_id) ON DELETE CASCADE,
  attempt_number INTEGER NOT NULL, route_id TEXT NOT NULL, route_revision TEXT NOT NULL,
  state TEXT NOT NULL, session_id TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
  error_code TEXT, error_detail_redacted TEXT, UNIQUE(batch_id, attempt_number)
);
CREATE TABLE usage_records (
  usage_id TEXT PRIMARY KEY, batch_attempt_id TEXT NOT NULL REFERENCES batch_attempts(batch_attempt_id) ON DELETE CASCADE,
  provider_id TEXT NOT NULL, route_id TEXT NOT NULL, input_units INTEGER NOT NULL, output_units INTEGER NOT NULL,
  estimated_input_tokens INTEGER NOT NULL, estimated_output_tokens INTEGER NOT NULL,
  reported_input_tokens INTEGER, reported_output_tokens INTEGER, estimated_cost REAL NOT NULL,
  actual_cost REAL, currency TEXT NOT NULL, pricing_revision TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX idx_batches_job_state ON batches(job_id, state, ordinal);
CREATE INDEX idx_batch_attempts_batch ON batch_attempts(batch_id, attempt_number);
"""

V3_DDL = """
CREATE TABLE terminology_entries (
  term_id TEXT PRIMARY KEY, source_language TEXT NOT NULL, target_language TEXT NOT NULL,
  source_term TEXT NOT NULL, approved_target TEXT NOT NULL, scope TEXT NOT NULL,
  scope_id TEXT, domain TEXT, status TEXT NOT NULL, case_policy TEXT NOT NULL,
  match_policy TEXT NOT NULL, notes TEXT NOT NULL, revision INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE terminology_history (
  history_id TEXT PRIMARY KEY, term_id TEXT NOT NULL, revision INTEGER NOT NULL,
  payload_json TEXT NOT NULL, changed_at TEXT NOT NULL
);
CREATE INDEX idx_terms_lookup ON terminology_entries(source_language,target_language,status,scope,scope_id);
"""

V4_DDL = """
ALTER TABLE jobs ADD COLUMN project_id TEXT;
ALTER TABLE jobs ADD COLUMN client_id TEXT;
ALTER TABLE jobs ADD COLUMN domain TEXT;
ALTER TABLE batches ADD COLUMN terminology_fingerprint TEXT NOT NULL DEFAULT '';
ALTER TABLE batches ADD COLUMN effective_term_ids_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE batches ADD COLUMN prompt_revision TEXT NOT NULL DEFAULT 'translation_prompt_v1';
"""

V5_DDL = """
CREATE TABLE qa_findings (
  finding_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  batch_id TEXT REFERENCES batches(batch_id) ON DELETE CASCADE,
  unit_id TEXT REFERENCES units(unit_id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  severity TEXT NOT NULL,
  detail_redacted TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_qa_findings_job ON qa_findings(job_id, batch_id, unit_id);
"""

V6_DDL = """
CREATE TABLE job_glossaries (
  job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
  revision INTEGER NOT NULL, fingerprint TEXT NOT NULL, mandatory_fingerprint TEXT NOT NULL,
  artifact_id TEXT REFERENCES artifacts(artifact_id), prepared_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE job_glossary_terms (
  job_term_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES job_glossaries(job_id) ON DELETE CASCADE,
  merge_key TEXT NOT NULL, normalized_source TEXT NOT NULL, source_term TEXT NOT NULL,
  target_term TEXT NOT NULL, source_language TEXT NOT NULL, target_language TEXT NOT NULL,
  status TEXT NOT NULL, origin TEXT NOT NULL, scope TEXT NOT NULL, domain TEXT,
  occurrence_count INTEGER NOT NULL, source_file TEXT, source_location TEXT,
  source_context TEXT, confidence REAL, reason TEXT NOT NULL, notes TEXT NOT NULL,
  termbase_term_id TEXT, actor TEXT NOT NULL, revision INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(job_id, merge_key)
);
CREATE TABLE job_glossary_occurrences (
  job_term_id TEXT NOT NULL REFERENCES job_glossary_terms(job_term_id) ON DELETE CASCADE,
  source_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  source_file TEXT NOT NULL, source_location TEXT NOT NULL, source_context TEXT NOT NULL,
  occurrence_count INTEGER NOT NULL,
  PRIMARY KEY(job_term_id, source_artifact_id, source_location)
);
CREATE TABLE job_glossary_history (
  history_id TEXT PRIMARY KEY,
  job_term_id TEXT NOT NULL REFERENCES job_glossary_terms(job_term_id) ON DELETE CASCADE,
  revision INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL,
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE job_glossary_findings (
  finding_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES job_glossaries(job_id) ON DELETE CASCADE,
  code TEXT NOT NULL, normalized_source TEXT NOT NULL, detail TEXT NOT NULL,
  created_at TEXT NOT NULL, UNIQUE(job_id, code, normalized_source, detail)
);
CREATE INDEX idx_job_terms_job_source ON job_glossary_terms(job_id, normalized_source, status);
CREATE INDEX idx_job_occurrences_source ON job_glossary_occurrences(source_artifact_id);
INSERT INTO job_glossaries(job_id, revision, fingerprint, mandatory_fingerprint,
                           artifact_id, prepared_at, created_at, updated_at)
SELECT job_id, 0, '', '', NULL, NULL, created_at, updated_at FROM jobs;
"""

V7_DDL = """
CREATE TABLE conversations (
  conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE conversation_messages (
  message_id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL,
  job_id TEXT REFERENCES jobs(job_id), created_at TEXT NOT NULL
);
CREATE TABLE conversation_attachments (
  attachment_id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id), filename TEXT NOT NULL,
  attachment_kind TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX idx_messages_conversation ON conversation_messages(conversation_id, created_at);
"""

V8_DDL = """
CREATE TABLE review_items (
  review_item_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
  unit_id TEXT NOT NULL REFERENCES units(unit_id) ON DELETE CASCADE,
  candidate_json TEXT NOT NULL, execution_fingerprint TEXT NOT NULL,
  findings_json TEXT NOT NULL, status TEXT NOT NULL, decision TEXT, actor TEXT,
  decided_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX idx_review_items_job ON review_items(job_id, status, created_at);
"""
