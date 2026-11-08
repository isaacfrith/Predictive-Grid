-- History and app events share one shape and one set of rules (ref.work_event_problem).
-- Bronze is append-only, so the latest version of each event is kept here (docs/adr/0006).

CREATE TEMPORARY VIEW history_event AS
SELECT
  *,
  ${catalog}.ref.work_event_problem(
    transformer_id, event_ts, entered_at, event_type, overall_condition, bushing_condition, tank_corrosion,
    arrestor_condition, failure_mode, replaced_with_transformer_id
  ) AS problem
FROM (
  SELECT
    event_id, transformer_id, CAST(NULL AS STRING) AS pole_id, event_ts, entered_at,
    entered_at AS updated_at,
    lower(trim(event_type)) AS event_type,
    crew_id, oil_leak, bushing_condition, tank_corrosion, arrestor_condition, overall_condition,
    lower(trim(failure_mode)) AS failure_mode,
    replaced_with_transformer_id,
    CAST(NULL AS STRING) AS new_manufacturer,
    notes,
    'history' AS source
  FROM STREAM(bronze.work_event_history)
);

CREATE TEMPORARY VIEW app_event AS
SELECT
  *,
  ${catalog}.ref.work_event_problem(
    transformer_id, event_ts, entered_at, event_type, overall_condition, bushing_condition, tank_corrosion,
    arrestor_condition, failure_mode, replaced_with_transformer_id
  ) AS problem
FROM (
  SELECT
    event_id, transformer_id, pole_id, event_ts, entered_at, updated_at,
    lower(trim(event_type)) AS event_type,
    crew_id, oil_leak, bushing_condition, tank_corrosion, arrestor_condition, overall_condition,
    lower(trim(failure_mode)) AS failure_mode,
    replaced_with_transformer_id, new_manufacturer, notes, source
  FROM STREAM(bronze.app_work_event)
);

CREATE TEMPORARY VIEW valid_history_event AS
SELECT * EXCEPT (problem) FROM STREAM(history_event) WHERE problem IS NULL;

CREATE TEMPORARY VIEW valid_app_event AS
SELECT * EXCEPT (problem) FROM STREAM(app_event) WHERE problem IS NULL;

CREATE OR REFRESH STREAMING TABLE work_event
COMMENT 'Latest version of every valid Work Event, from history and the field app';

CREATE FLOW work_event_from_history AS AUTO CDC INTO work_event
FROM STREAM(valid_history_event)
KEYS (event_id)
SEQUENCE BY updated_at;

CREATE FLOW work_event_from_app AS AUTO CDC INTO work_event
FROM STREAM(valid_app_event)
KEYS (event_id)
SEQUENCE BY updated_at;

-- Expectations can't route rows to a table, so invalid events are split out here explicitly.
CREATE OR REFRESH STREAMING TABLE work_event_quarantine
COMMENT 'Work Events that failed validation, with the reason';

CREATE FLOW work_event_quarantine_from_history AS INSERT INTO work_event_quarantine BY NAME
SELECT * FROM STREAM(history_event) WHERE problem IS NOT NULL;

CREATE FLOW work_event_quarantine_from_app AS INSERT INTO work_event_quarantine BY NAME
SELECT * FROM STREAM(app_event) WHERE problem IS NOT NULL;
