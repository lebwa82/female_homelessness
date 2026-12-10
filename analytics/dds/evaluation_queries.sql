-- Evaluation-only reference SQL. Keep out of model context, like expected answers.
-- $1 is the trusted account_id supplied by the evaluation environment.

-- name: consultation_requests_moscow_day
SELECT count(*) AS consultation_requests_created
FROM dds.fact_consultation_request
WHERE account_id=$1 AND deleted_at IS NULL
  AND requested_at >= TIMESTAMPTZ '2026-12-09 00:00:00+03'
  AND requested_at < TIMESTAMPTZ '2026-12-10 00:00:00+03';

-- name: consultation_completion_seven_day_cohort
SELECT count(*) AS cohort_requests,
       count(*) FILTER (WHERE state='completed'
         AND completed_at >= requested_at
         AND completed_at <= requested_at + interval '7 days') AS completed_within_7_days
FROM dds.fact_consultation_request
WHERE account_id=$1 AND deleted_at IS NULL
  AND requested_at >= TIMESTAMPTZ '2026-11-01 00:00:00+03'
  AND requested_at < TIMESTAMPTZ '2026-12-01 00:00:00+03';

-- name: certificate_records_without_status
SELECT record_kind, count(*) AS certificate_records
FROM dds.fact_certificate
WHERE account_id=$1 AND deleted_at IS NULL AND is_test IS FALSE AND status IS NULL
GROUP BY record_kind ORDER BY record_kind;

-- name: csat_monthly_mean
SELECT round(avg(rating), 4) AS csat_mean_rating, count(*) AS csat_rated_responses
FROM dds.fact_csat
WHERE account_id=$1 AND deleted_at IS NULL AND rating BETWEEN 1 AND 5
  AND created_at >= TIMESTAMPTZ '2026-11-01 00:00:00+03'
  AND created_at < TIMESTAMPTZ '2026-12-01 00:00:00+03';

-- name: consultation_completion_duration
SELECT avg(extract(epoch FROM completed_at-requested_at)) AS mean_completion_seconds,
       count(*) AS valid_intervals
FROM dds.fact_consultation_request
WHERE account_id=$1 AND deleted_at IS NULL AND state='completed'
  AND completed_at >= TIMESTAMPTZ '2026-12-01 00:00:00+03'
  AND completed_at < TIMESTAMPTZ '2026-12-08 00:00:00+03'
  AND requested_at IS NOT NULL AND completed_at >= requested_at;
