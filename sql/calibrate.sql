SELECT
    date_format(date_trunc('hour', created_at), '%Y-%m-%d %H:00:00 UTC') AS hour_utc,
    count(*) AS total_transactions,
    min(created_at) AS earliest_record_in_hour,
    max(created_at) AS latest_record_in_hour
FROM
    "analytics_db"."Table_Transactions"
WHERE
    created_at >= current_timestamp - interval '24' hour
GROUP BY
    1
ORDER BY
    1 DESC;
