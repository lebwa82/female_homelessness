-- Supplement metric_fixture.sql with diagnostic rows for the five ad-hoc questions.
-- November cohort: nine rows, four completed within 0..7 days inclusive.
-- December 1..7 completion durations: 168h + 1h + 27h = 196h over three rows.
-- December 9 Moscow creation day: three rows, with asymmetric controls around midnight.
INSERT INTO dds.fact_consultation_request
    (account_id, request_key, conversation_key, state, requested_at, completed_at,
     row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(conversation_id), 32, '0')::uuid,
       state, requested_at::timestamptz, completed_at::timestamptz,
       'evaluation', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 1001, 1, 'completed', '2026-11-29T21:00:00Z', '2026-12-06T21:00:00Z', NULL::text),
    (1, 1002, 1, 'completed', '2026-11-02T12:00:00Z', '2026-11-09T12:00:01Z', NULL),
    (1, 1003, 1, 'completed', '2026-11-03T12:00:00Z', '2026-11-03T11:00:00Z', NULL),
    (1, 1004, 1, 'completed', '2026-11-04T12:00:00Z', '2026-11-04T12:00:00Z', NULL),
    (1, 1005, 1, 'requested', '2026-11-05T12:00:00Z', '2026-11-05T13:00:00Z', NULL),
    (1, 1006, 1, 'completed', '2026-11-06T12:00:00Z', NULL, NULL),
    (1, 1007, 1, 'completed', '2026-11-07T12:00:00Z', '2026-11-07T13:00:00Z', '2026-12-01Z'),
    (2, 1008, 4, 'completed', '2026-11-08T12:00:00Z', '2026-11-08T13:00:00Z', NULL),
    (1, 1009, 1, 'completed', '2026-10-31T20:59:59Z', '2026-11-01T12:00:00Z', NULL),
    (1, 1101, 1, 'completed', '2026-12-01T00:00:00Z', '2026-12-01T01:00:00Z', NULL),
    (1, 1102, 1, 'completed', '2026-12-01T12:00:00Z', '2026-12-02T15:00:00Z', NULL),
    (1, 1103, 1, 'completed', '2026-12-02T12:00:00Z', '2026-12-02T11:00:00Z', NULL),
    (1, 1104, 1, 'completed', NULL, '2026-12-03T12:00:00Z', NULL),
    (1, 1105, 1, 'completed', '2026-12-03T12:00:00Z', NULL, NULL),
    (1, 1106, 1, 'requested', '2026-12-03T12:00:00Z', '2026-12-03T13:00:00Z', NULL),
    (1, 1107, 1, 'completed', '2026-12-03T12:00:00Z', '2026-12-03T14:00:00Z', '2026-12-04Z'),
    (2, 1108, 4, 'completed', '2026-12-03T12:00:00Z', '2026-12-03T22:00:00Z', NULL),
    (1, 1109, 1, 'completed', '2026-12-07T21:00:00Z', '2026-12-07T22:00:00Z', NULL),
    (1, 1110, 1, 'completed', '2026-12-01T00:00:00Z', '2026-11-30T20:59:59Z', NULL),
    (1, 1201, 1, 'requested', '2026-12-08T20:59:59Z', NULL, NULL),
    (1, 1202, 1, 'requested', '2026-12-08T21:00:00Z', NULL, NULL),
    (1, 1203, 1, 'requested', '2026-12-09T20:59:59Z', NULL, NULL),
    (1, 1204, 1, 'requested', '2026-12-09T21:00:00Z', NULL, NULL),
    (2, 1205, 4, 'requested', '2026-12-09T12:00:00Z', NULL, NULL),
    (1, 1206, 1, 'requested', '2026-12-09T12:00:00Z', NULL, '2026-12-10Z'),
    (1, 1207, 1, 'requested', '2026-12-08T21:00:01Z', NULL, NULL)
) AS r(account_id, id, conversation_id, state, requested_at, completed_at, deleted_at);
