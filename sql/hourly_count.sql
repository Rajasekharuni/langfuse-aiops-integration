SELECT
    date_format(date_trunc('hour', created_at), '%Y-%m-%d %H:00:00 UTC') AS hour_window,
    count(*) AS record_count
FROM
    "analytics_db"."Table_Transactions"
WHERE
    created_at >= current_timestamp - interval '6' hour
GROUP BY
    1
ORDER BY
    1 DESC;
