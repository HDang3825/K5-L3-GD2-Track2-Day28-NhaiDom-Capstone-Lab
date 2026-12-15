WITH sales AS (
 SELECT account_id, count(*) AS confirmed_orders, sum(amount_vnd)::BIGINT AS confirmed_total_vnd
 FROM orders WHERE status IN ('confirmed','paid') GROUP BY account_id
), requests AS (
 SELECT account_id, count(*) AS open_requests FROM credit_requests WHERE status='submitted' GROUP BY account_id
)
SELECT a.id,a.display_name,a.region,a.segment,a.status,a.credit_vnd,
 coalesce(confirmed_orders,0) AS confirmed_orders,coalesce(confirmed_total_vnd,0) AS confirmed_total_vnd,
 coalesce(open_requests,0) AS open_requests
FROM accounts a LEFT JOIN sales ON sales.account_id=a.id LEFT JOIN requests ON requests.account_id=a.id
ORDER BY a.id
