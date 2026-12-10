-- Synthetic metadata only. Every expectation in test_metrics.py is hand-counted.
-- November 1 at 21:00 UTC is November 2 in Moscow.
INSERT INTO dds.fact_conversation (account_id, conversation_key, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, 'fixture', now(), deleted_at::timestamptz
FROM (VALUES (1, 1, NULL::text), (1, 2, NULL), (1, 3, NULL),
             (2, 4, NULL), (1, 5, '2026-12-01Z')) AS r(account_id, id, deleted_at);

INSERT INTO dds.fact_consultation_request
    (account_id, request_key, conversation_key, state, requested_at, completed_at,
     row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(conversation_id), 32, '0')::uuid,
       state, requested_at::timestamptz, completed_at::timestamptz,
       'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 101, 1, 'completed', '2026-11-01T20:59:59Z', '2026-11-01T21:00:00Z', NULL::text),
    (1, 102, 1, 'completed', '2026-11-01T21:00:00Z', '2026-11-02T21:00:00Z', NULL),
    (1, 103, 2, 'completed', NULL, '2026-11-01T22:00:00Z', NULL),
    (1, 104, 2, 'completed', '2026-11-01T12:00:00Z', NULL, NULL),
    (1, 105, 2, 'requested', NULL, '2026-11-05T12:00:00Z', NULL),
    (1, 106, 1, 'completed', '2026-11-01T10:00:00Z', '2026-11-01T23:00:00Z', '2026-12-01Z'),
    (2, 201, 4, 'completed', '2026-11-01T21:00:00Z', '2026-11-01T22:00:00Z', NULL)
) AS r(account_id, id, conversation_id, state, requested_at, completed_at, deleted_at);

INSERT INTO dds.fact_message
    (account_id, message_key, conversation_key, message_type, private,
     row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(conversation_id), 32, '0')::uuid,
       message_type, private, 'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 1, 1, 0, false, NULL::text), (1, 2, 1, 1, false, NULL),
    (1, 3, 1, 2, false, NULL), (1, 4, 1, 0, true, NULL),
    (1, 5, 1, 0, NULL, NULL), (1, 6, 1, 0, false, '2026-12-01Z'),
    (2, 7, 4, 0, false, NULL),
    -- An unresolved cross-account key must never attach to account 1's conversation.
    (2, 8, 1, 1, false, NULL),
    (1, 9, 5, 1, false, NULL), (1, 10, 1, NULL, false, NULL),
    (1, 11, 1, 3, false, NULL)
) AS r(account_id, id, conversation_id, message_type, private, deleted_at);

INSERT INTO dds.fact_certificate
    (account_id, certificate_key, record_kind, status, is_test, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, record_kind, status, is_test,
       'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 301, 'certificate', 'delivered', false, NULL::text),
    (1, 302, 'historical_issuance', 'accepted', false, NULL),
    (1, 303, 'certificate', 'delivered', true, NULL),
    (1, 304, 'certificate', 'delivered', NULL, NULL),
    (1, 305, 'certificate', 'delivered', false, '2026-12-01Z'),
    (1, 306, 'certificate', NULL, false, NULL),
    (1, 307, NULL, 'delivered', false, NULL),
    (1, 308, 'certificate', 'delivered', false, NULL),
    (2, 309, 'certificate', 'delivered', false, NULL),
    (1, 310, 'historical_issuance', NULL, false, NULL)
) AS r(account_id, id, record_kind, status, is_test, deleted_at);

INSERT INTO dds.fact_certificate_request
    (account_id, certificate_request_key, status, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, status,
       'fixture', now(), deleted_at::timestamptz
FROM (VALUES (1, 401, 'waiting', NULL::text), (1, 402, NULL, NULL),
             (1, 403, 'waiting', '2026-12-01Z'), (2, 404, 'waiting', NULL)
) AS r(account_id, id, status, deleted_at);

INSERT INTO dds.bridge_certificate_request_event
    (account_id, event_key, certificate_request_key, row_hash, loaded_at)
SELECT 1, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(401), 32, '0')::uuid, 'fixture', now()
FROM (VALUES (501), (502), (503)) AS r(id);

INSERT INTO dds.fact_csat
    (account_id, csat_key, created_at, rating, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, created_at::timestamptz, rating,
       'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 601, '2026-11-01T20:59:59Z', 4, NULL::text),
    (1, 602, '2026-11-01T21:00:00Z', 1, NULL),
    (1, 603, '2026-11-01T22:00:00Z', 5, NULL),
    (1, 604, '2026-11-01T22:00:00Z', NULL, NULL),
    (1, 605, '2026-11-01T22:00:00Z', 6, NULL),
    (1, 606, '2026-11-01T22:00:00Z', 0, NULL),
    (1, 607, '2026-11-01T22:00:00Z', 5, '2026-12-01Z'),
    (1, 608, NULL, 5, NULL),
    (2, 609, '2026-11-01T21:00:00Z', 5, NULL),
    (1, 610, '2026-11-01T22:00:00Z', -1, NULL)
) AS r(account_id, id, created_at, rating, deleted_at);

INSERT INTO dds.fact_followup
    (account_id, followup_key, conversation_key, state, sent_at, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(conversation_id), 32, '0')::uuid,
       state, sent_at::timestamptz, 'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 701, 1, 'sent', '2026-11-02T12:00:00Z', NULL::text),
    (1, 702, 1, 'answered', NULL, NULL),
    (1, 703, 2, 'answered', '2026-11-03T12:00:00Z', NULL),
    (1, 704, 2, 'expired', '2026-11-03T12:00:00Z', NULL),
    (1, 705, 1, 'sent', '2026-11-02T12:00:00Z', '2026-12-01Z'),
    (2, 706, 4, 'sent', NULL, NULL)
) AS r(account_id, id, conversation_id, state, sent_at, deleted_at);

INSERT INTO dds.dim_label (account_id, label_key, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, 'fixture', now(), deleted_at::timestamptz
FROM (VALUES (1, 1, NULL::text), (1, 2, NULL), (1, 3, '2026-12-01Z'), (2, 4, NULL)
) AS r(account_id, id, deleted_at);

INSERT INTO dds.dim_tag (account_id, tag_key, row_hash, loaded_at)
SELECT CASE WHEN id=4 THEN 2 ELSE 1 END,
       lpad(to_hex(id), 32, '0')::uuid, 'fixture', now()
FROM generate_series(1, 7) AS r(id);

INSERT INTO dds.bridge_label_tag (account_id, label_key, tag_key, row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(label_id), 32, '0')::uuid,
       lpad(to_hex(tag_id), 32, '0')::uuid, 'fixture', now(), deleted_at::timestamptz
FROM (VALUES (1, 1, 1, NULL::text), (1, 2, 2, NULL), (1, 3, 3, NULL),
             (2, 4, 4, NULL), (1, 1, 5, '2026-12-01Z'), (1, 1, 6, NULL), (1, 1, 7, NULL)
) AS r(account_id, label_id, tag_id, deleted_at);

INSERT INTO dds.bridge_object_tag
    (account_id, tagging_key, tag_key, taggable_type, object_key, context,
     row_hash, loaded_at, deleted_at)
SELECT account_id, lpad(to_hex(id), 32, '0')::uuid, lpad(to_hex(tag_id), 32, '0')::uuid,
       taggable_type, lpad(to_hex(object_id), 32, '0')::uuid, context,
       'fixture', now(), deleted_at::timestamptz
FROM (VALUES
    (1, 801, 1, 'Conversation', 1, 'labels', NULL::text),
    (1, 802, 2, 'Conversation', 1, 'labels', NULL),
    (1, 803, 3, 'Conversation', 2, 'labels', NULL),
    (1, 804, 1, 'Conversation', 2, 'other', NULL),
    (1, 805, 1, 'Contact', 2, 'labels', NULL),
    (1, 806, 5, 'Conversation', 2, 'labels', NULL),
    (1, 807, 6, 'Conversation', 2, 'labels', '2026-12-01Z'),
    (1, 808, 7, 'Conversation', 2, 'other', NULL),
    (2, 809, 4, 'Conversation', 4, 'labels', NULL),
    (2, 810, 4, 'Conversation', 3, 'labels', NULL),
    (1, 811, 1, 'Conversation', 5, 'labels', NULL)
) AS r(account_id, id, tag_id, taggable_type, object_id, context, deleted_at);
