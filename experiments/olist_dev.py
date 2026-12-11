"""Development tasks and reference queries."""
from .olist_tasks import Task


DEV = (
    Task("D01", "Сколько всего заказов в Olist с любым статусом?",
         "SELECT 'all' label, count(*) value FROM orders", scalar=True),
    Task("D02", "Покажи товарную выручку доставленных заказов по месяцам покупки в 2017 году.",
         """SELECT to_char(o.order_purchase_timestamp, 'YYYY-MM') label, sum(i.price) value
            FROM orders o JOIN order_items i USING (order_id)
            WHERE o.order_status='delivered' AND o.order_purchase_timestamp >= '2017-01-01'
            AND o.order_purchase_timestamp < '2018-01-01' GROUP BY 1""", "line"),
    Task("D03", "Покажи общую сумму записанных оплат по способам оплаты, все статусы.",
         "SELECT payment_type label, sum(payment_value) value FROM order_payments GROUP BY 1"),
    Task("D04", "Сколько было фактических возвратов товара?",
         expected_status="unsupported", concepts=("возврат", "нет")),
)
