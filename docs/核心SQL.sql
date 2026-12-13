-- SQLite dialect; `events` is the validated derived table created by src/analyze.py.
-- These queries are for reviewer inspection; the Python pipeline executes its own SQL.

-- Daily traffic and purchase penetration: do not count all behavior as PV.
SELECT date,
       SUM(behavior = 1) AS pv,
       COUNT(DISTINCT user_id) AS active_users,
       COUNT(DISTINCT CASE WHEN behavior = 4 THEN user_id END) AS buyers,
       1.0 * COUNT(DISTINCT CASE WHEN behavior = 4 THEN user_id END)
           / NULLIF(COUNT(DISTINCT user_id), 0) AS buyer_rate
FROM events
GROUP BY date
ORDER BY date;

-- Observable view -> purchase paths at the same user-item pair.
-- Strict comparison excludes same-hour ambiguity. No fixed follow-up window.
WITH pairs AS (
    SELECT user_id, item_id,
           MIN(CASE WHEN behavior = 1 THEN time END) AS first_view,
           MAX(CASE WHEN behavior = 4 THEN time END) AS last_buy
    FROM events
    GROUP BY user_id, item_id
)
SELECT SUM(first_view IS NOT NULL) AS viewed_pairs,
       SUM(first_view IS NOT NULL AND last_buy > first_view) AS later_bought_pairs
FROM pairs;

-- Repeated purchase on distinct natural dates, not repeated purchase of one product.
WITH purchase_days AS (
    SELECT user_id, COUNT(DISTINCT date) AS days
    FROM events
    WHERE behavior = 4
    GROUP BY user_id
)
SELECT COUNT(*) AS buyers,
       SUM(days >= 2) AS repeat_buyers,
       1.0 * SUM(days >= 2) / NULLIF(COUNT(*), 0) AS repeat_ratio
FROM purchase_days;

-- Consecutive purchase-day intervals: remove same-day multiplicity first.
WITH days AS (
    SELECT DISTINCT user_id, date
    FROM events
    WHERE behavior = 4
), intervals AS (
    SELECT julianday(date) - julianday(
        LAG(date) OVER (PARTITION BY user_id ORDER BY date)
    ) AS gap_days
    FROM days
)
SELECT CAST(gap_days AS INTEGER) AS gap_days, COUNT(*) AS intervals
FROM intervals
WHERE gap_days IS NOT NULL
GROUP BY gap_days
ORDER BY gap_days;
