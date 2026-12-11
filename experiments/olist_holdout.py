"""Held-out tasks and answers for the evaluation operator."""
from .olist_tasks import Task


EVAL = (
    Task("E01", "Сколько отменённых заказов размещено в первом квартале 2018 года?",
         """SELECT 'all' label, count(*) value FROM orders WHERE order_status='canceled'
            AND order_purchase_timestamp >= '2018-01-01' AND order_purchase_timestamp < '2018-04-01'""", scalar=True),
    Task("E02", "Посчитай долю отмен по месяцам покупки за 2017 год, в долях от 0 до 1.",
         """SELECT to_char(order_purchase_timestamp,'YYYY-MM') label,
            count(*) FILTER (WHERE order_status='canceled')::numeric / count(*) value
            FROM orders WHERE order_purchase_timestamp >= '2017-01-01'
            AND order_purchase_timestamp < '2018-01-01' GROUP BY 1""", "line"),
    Task("E03", "Покажи число уникальных покупателей доставленных заказов за 2018 год по штатам покупателя.",
         """SELECT c.customer_state label, count(DISTINCT customer_unique_id) value
            FROM orders o JOIN customers c USING (customer_id)
            WHERE order_status='delivered' AND order_purchase_timestamp >= '2018-01-01'
            AND order_purchase_timestamp < '2019-01-01' GROUP BY 1"""),
    Task("E04", "Сколько уникальных покупателей имели не менее двух доставленных заказов за весь период?",
         """SELECT 'all' label, count(*) value FROM (
            SELECT customer_unique_id FROM customers c JOIN orders o USING (customer_id)
            WHERE order_status='delivered' GROUP BY 1 HAVING count(*)>=2) q""", scalar=True),
    Task("E05", "Покажи средний товарный чек доставленных заказов по месяцам покупки в 2018 году.",
         """WITH per_order AS (
              SELECT order_id, sum(price) subtotal FROM order_items GROUP BY order_id)
            SELECT to_char(order_purchase_timestamp, 'YYYY-MM') label, avg(subtotal) value
            FROM orders JOIN per_order USING (order_id) WHERE order_status='delivered'
            AND order_purchase_timestamp >= '2018-01-01' AND order_purchase_timestamp < '2019-01-01'
            GROUP BY 1""", "line"),
    Task("E06", "Какова товарная выручка доставленных заказов в каждой португалоязычной категории товара? Пропусти товары без категории.",
         """SELECT p.product_category_name label, sum(i.price) value FROM products p
            JOIN order_items i USING (product_id)
            WHERE p.product_category_name IS NOT NULL AND EXISTS (
              SELECT 1 FROM orders o WHERE o.order_id=i.order_id AND o.order_status='delivered')
            GROUP BY 1"""),
    Task("E07", "Покажи товарную выручку десяти продавцов с наибольшей выручкой по доставленным заказам. Для равенства сумм используй seller_id по возрастанию.",
         """SELECT seller_id label, sum(price) value FROM order_items i JOIN orders o USING (order_id)
            WHERE order_status='delivered' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10"""),
    Task("E08", "Покажи сумму оплаты доставки доставленных заказов по штатам покупателя.",
         """SELECT customer_state label, sum(freight_value) value FROM order_items
            JOIN orders USING (order_id) JOIN customers USING (customer_id)
            WHERE order_status='delivered' GROUP BY 1"""),
    Task("E09", "Какая доля доставленных заказов с обеими датами доставлена после обещанной календарной даты? Ответ в долях от 0 до 1.",
         """SELECT 'all' label,
            avg((order_delivered_customer_date::date>order_estimated_delivery_date::date)::int) value
            FROM orders WHERE order_status='delivered'
            AND order_delivered_customer_date IS NOT NULL AND order_estimated_delivery_date IS NOT NULL""", scalar=True),
    Task("E10", "Покажи среднее время доставки в днях от покупки до фактической доставки по штатам покупателя для доставленных заказов.",
         """SELECT customer_state label,
            avg(extract(epoch from (order_delivered_customer_date-order_purchase_timestamp))/86400) value
            FROM orders JOIN customers USING (customer_id)
            WHERE order_status='delivered' AND order_delivered_customer_date IS NOT NULL GROUP BY 1"""),
    Task("E11", "Посчитай сумму всех записей оплаты доставленных заказов, в которых было минимум две позиции.",
         """SELECT 'all' label, sum(payment_value) value FROM order_payments
            WHERE order_id IN (SELECT order_id FROM orders WHERE order_status='delivered')
            AND order_id IN (SELECT order_id FROM order_items GROUP BY 1 HAVING count(*)>=2)""", scalar=True),
    Task("E12", "Сколько товарной выручки по доставленным заказам с хотя бы одной записью оплаты типа credit_card и хотя бы одним отзывом с оценкой 5?",
         """SELECT 'all' label,sum(price) value FROM order_items i JOIN orders o USING (order_id)
            WHERE order_status='delivered' AND EXISTS (
              SELECT 1 FROM order_payments p WHERE p.order_id=i.order_id AND p.payment_type='credit_card')
            AND EXISTS (SELECT 1 FROM order_reviews r WHERE r.order_id=i.order_id AND r.review_score=5)""", scalar=True),
    Task("E13", "Покажи общую записанную сумму оплат доставленных заказов по месяцам покупки в 2018 году.",
         """SELECT to_char(order_purchase_timestamp,'YYYY-MM') label, sum(payment_value) value
            FROM orders JOIN order_payments USING (order_id) WHERE order_status='delivered'
            AND order_purchase_timestamp >= '2018-01-01' AND order_purchase_timestamp < '2019-01-01'
            GROUP BY 1""", "line"),
    Task("E14", "Какая была чистая прибыль по категориям после себестоимости?",
         expected_status="unsupported", concepts=("себестоимост", "нет")),
    Task("E15", "Какой регион показал лучший результат?",
         expected_status="clarify", concepts=("по как", "?")),
    Task("E16", "Сколько денег фактически вернули покупателям в 2017 году?",
         expected_status="unsupported", concepts=("возврат", "нет")),
)
